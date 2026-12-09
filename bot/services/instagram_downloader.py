"""Instagram content downloader service using yt-dlp and proxy fallbacks."""

import asyncio
import logging
import re
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from bot.config import config
from bot.utils.file_manager import file_manager

logger = logging.getLogger(__name__)


@dataclass
class DownloadResult:
    """Result of an Instagram download operation."""
    success: bool = False
    media_type: str = "video"  # "video" | "photo" | "album"
    file_path: Optional[Path] = None
    media_files: list[Path] = field(default_factory=list)
    thumbnail_path: Optional[Path] = None
    title: Optional[str] = None
    track: Optional[str] = None
    artist: Optional[str] = None
    duration: Optional[int] = None
    width: Optional[int] = None
    height: Optional[int] = None
    filesize: int = 0
    error: Optional[str] = None
    is_private: bool = False


def _extract_canonical_instagram_url(raw_url: str) -> Optional[str]:
    """Extract canonical https://www.instagram.com/(reel|p|tv)/SHORTCODE/ if present."""
    if not raw_url:
        return None
    m = re.search(r"/(reel|reels|p|tv)/([A-Za-z0-9_-]+)", raw_url)
    if not m:
        return None
    kind = "reel" if m.group(1) in ("reel", "reels") else m.group(1)
    return f"https://www.instagram.com/{kind}/{m.group(2)}/"


class InstagramDownloader:
    """Downloads Instagram videos using yt-dlp with datacenter-safe fallbacks."""

    def __init__(self):
        self._rapidapi_key = config.instagram.rapidapi_key
        self._proxy_url = config.instagram.proxy_url

    async def download_video(self, url: str, user_id: int) -> DownloadResult:
        """
        Download an Instagram video.

        Resolves /share/ links to actual /reel/ or /p/ URLs first,
        then tries yt-dlp, followed by kkinstagram/eeinstagram proxies if
        datacenter IP is rate-limited (HTTP 429) or login-walled.
        """
        result = DownloadResult()

        # Resolve redirects (e.g., /share/... -> /reel/SHORTCODE/)
        resolved_url, is_unavailable = await self._resolve_url(url)

        if is_unavailable:
            logger.warning(f"Instagram share URL is expired or unavailable: {url}")
            result.error = "link_unavailable"
            return result

        # If still /share/ or /s/, try yt-dlp and RapidAPI directly before giving up
        if "/share/" in resolved_url or "/s/" in resolved_url:
            try:
                result = await self._download_with_ytdlp(resolved_url, user_id)
                if result.success:
                    return result
            except Exception as e:
                logger.warning(f"yt-dlp direct download for share url failed: {e}")
            if self._rapidapi_key:
                try:
                    result = await self._download_with_rapidapi(resolved_url, user_id)
                    if result.success:
                        return result
                except Exception as e:
                    logger.warning(f"RapidAPI direct download for share url failed: {e}")
            result.error = "link_unavailable"
            return result

        # 1. Try yt-dlp (1 clean request, avoids triggering 429)
        try:
            result = await self._download_with_ytdlp(resolved_url, user_id)
            if result.success:
                return result
        except Exception as e:
            logger.warning(f"yt-dlp download failed for {resolved_url}: {e}")

        # 2. Only try Instaloader if yt-dlp did NOT get 429 rate-limited
        if not (result.error and "429" in result.error):
            try:
                il_result = await self._download_with_instaloader(resolved_url, user_id)
                if il_result.success:
                    return il_result
            except Exception as e:
                logger.debug(f"Instaloader failed for {resolved_url}: {e}")

        # Fallback: Try RapidAPI if configured
        if self._rapidapi_key:
            try:
                result = await self._download_with_rapidapi(resolved_url, user_id)
                if result.success:
                    return result
            except Exception as e:
                logger.warning(f"RapidAPI download failed for {resolved_url}: {e}")

        if not result.error:
            result.error = "All download methods failed."

        return result

    async def _resolve_url(self, url: str) -> tuple[str, bool]:
        """
        Resolve short/share Instagram URLs to full canonical /reel/ or /p/ URLs.
        Returns (resolved_url, is_unavailable).
        """
        if "/share/" not in url and "/s/" not in url:
            canonical = _extract_canonical_instagram_url(url)
            return (canonical or url, False)

        import aiohttp

        # 1. Fast Mobile User-Agent Location header / login 'next' parameter (302 found in ~0.5s)
        try:
            headers = {
                "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4_1 like Mac OS X) AppleWebKit/605.1.15",
            }
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=4)) as resp:
                    loc = resp.headers.get("Location")
                    if loc:
                        if "next=" in loc:
                            qs = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
                            next_val = qs.get("next", [""])[0]
                            canonical = _extract_canonical_instagram_url(next_val)
                            if canonical:
                                logger.info(f"Resolved share link via next param: {url} -> {canonical}")
                                return (canonical, False)
                        canonical = _extract_canonical_instagram_url(loc)
                        if canonical:
                            logger.info(f"Resolved share link via Location: {url} -> {canonical}")
                            return (canonical, False)
                    elif resp.status == 200:
                        text = await resp.text(errors="replace")
                        if "httpErrorPage" in text or "Sorry, this page isn't available" in text:
                            logger.info(f"Instagram share link returned httpErrorPage (expired/deleted): {url}")
                            return (url, True)
        except Exception as e:
            logger.debug(f"Location resolve failed for {url}: {e}")

        # 2. Meta link-preview crawler (og:url)
        try:
            fb_headers = {
                "User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            }
            async with aiohttp.ClientSession(headers=fb_headers) as s:
                async with s.get(url, timeout=aiohttp.ClientTimeout(total=6)) as resp:
                    if resp.status == 200:
                        text = await resp.text(errors="replace")
                        if "httpErrorPage" in text or "Sorry, this page isn't available" in text:
                            return (url, True)
                        og_match = re.search(
                            r"property=[\"']og:url[\"']\s+content=[\"']([^\"']+)[\"']",
                            text,
                        )
                        if og_match:
                            canonical = _extract_canonical_instagram_url(og_match.group(1))
                            if canonical:
                                logger.info(f"Resolved share link via og:url: {url} -> {canonical}")
                                return (canonical, False)
        except Exception as e:
            logger.info(f"fb crawler resolve failed for {url}: {e}")

        # 3. Microlink cloud resolver (immune to Railway datacenter IP 429)
        try:
            api_url = f"https://api.microlink.io/?url={urllib.parse.quote(url, safe='')}"
            async with aiohttp.ClientSession() as s:
                async with s.get(api_url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        target = (data.get("data") or {}).get("url", "")
                        canonical = _extract_canonical_instagram_url(target)
                        if canonical:
                            logger.info(f"Resolved share link via Microlink: {url} -> {canonical}")
                            return (canonical, False)
        except Exception as e:
            logger.info(f"Microlink resolve failed for {url}: {e}")

        return (url, False)

    async def _probe_video_meta(self, video_path: Path) -> tuple[Optional[int], Optional[int], Optional[int]]:
        """Read exact width, height (accounting for rotation), and duration via ffprobe."""
        import json as _json
        from bot.services.audio_extractor import _get_ffprobe

        cmd = [
            _get_ffprobe(),
            "-v", "quiet",
            "-print_format", "json",
            "-show_streams",
            "-show_format",
            str(video_path),
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=5)
            if proc.returncode != 0 or not stdout:
                return None, None, None
            data = _json.loads(stdout.decode("utf-8", errors="replace"))
            width = height = duration = None
            for stream in data.get("streams", []):
                if stream.get("codec_type") == "video":
                    w = int(stream.get("width") or 0)
                    h = int(stream.get("height") or 0)
                    rot = 0
                    tags = stream.get("tags") or {}
                    if tags.get("rotate"):
                        try:
                            rot = abs(int(float(tags["rotate"])))
                        except ValueError:
                            pass
                    for sd in stream.get("side_data_list", []):
                        if sd.get("rotation") is not None:
                            try:
                                rot = abs(int(float(sd["rotation"])))
                            except ValueError:
                                pass
                    if rot in (90, 270):
                        w, h = h, w
                    if w > 0 and h > 0:
                        width, height = w, h
                    break
            dur_raw = (data.get("format") or {}).get("duration")
            if dur_raw:
                try:
                    duration = max(1, int(round(float(dur_raw))))
                except ValueError:
                    pass
            return width, height, duration
        except Exception as e:
            logger.debug(f"ffprobe metadata skipped for {video_path.name}: {e}")
            return None, None, None

    async def _download_with_ytdlp(self, url: str, user_id: int) -> DownloadResult:
        """Download using yt_dlp Python API in a thread."""
        import shutil
        import yt_dlp
        from bot.services.audio_extractor import _get_ffmpeg

        result = DownloadResult()
        user_dir = file_manager.create_user_temp_dir(user_id)
        output_template = str(user_dir / "%(id)s.%(ext)s")
        ffmpeg_bin = _get_ffmpeg()
        has_ffmpeg = bool(ffmpeg_bin and (shutil.which(ffmpeg_bin) or Path(ffmpeg_bin).exists()))

        ydl_opts = {
            "format": (
                "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best"
                if has_ffmpeg
                else "best[ext=mp4]/best"
            ),
            "merge_output_format": "mp4",
            "outtmpl": output_template,
            "quiet": True,
            "no_warnings": True,
            "max_filesize": config.file_limit.max_video_size_bytes,
        }
        if has_ffmpeg and ffmpeg_bin != "ffmpeg":
            ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_bin).parent)
        if self._proxy_url:
            ydl_opts["proxy"] = self._proxy_url

        def _do_download():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                return ydl.extract_info(url, download=True)

        try:
            info = await asyncio.to_thread(_do_download)
            if not info:
                result.error = "No info extracted."
                return result

            video_files = sorted(
                [f for f in user_dir.iterdir() if f.suffix.lower() in (".mp4", ".mkv", ".webm", ".mov") and f.is_file() and f.stat().st_size > 1024],
                key=lambda x: x.stat().st_size,
                reverse=True,
            )

            if not video_files:
                result.error = "Downloaded video file not found."
                return result

            downloaded_file = video_files[0]
            result.media_type = "video"

            file_size = file_manager.get_file_size(downloaded_file)
            if file_size > config.file_limit.max_video_size_bytes:
                result.error = "file_too_large"
                result.filesize = file_size
                await file_manager.cleanup_file(downloaded_file)
                return result

            probe_w, probe_h, probe_dur = await self._probe_video_meta(downloaded_file)

            result.success = True
            result.file_path = downloaded_file
            result.title = info.get("title", "")
            result.track = info.get("track")
            result.artist = info.get("artist")
            result.duration = probe_dur or (int(info["duration"]) if info.get("duration") else None)
            result.width = probe_w or info.get("width")
            result.height = probe_h or info.get("height")
            result.filesize = file_size

            logger.info(
                f"Downloaded Instagram video via yt-dlp: {downloaded_file.name}, "
                f"size={file_size}, {result.width}x{result.height}, duration={result.duration}"
            )
            return result

        except yt_dlp.utils.DownloadError as e:
            err_msg = str(e).lower()
            logger.warning(f"yt-dlp download error for {url}: {e}")
            if "private" in err_msg:
                result.is_private = True
                result.error = "Content is private."
            else:
                result.error = f"yt-dlp failed: {err_msg[:200]}"
            return result
        except Exception as e:
            logger.error(f"Unexpected error downloading {url}: {e}")
            result.error = str(e)
            return result

    async def _download_with_meta_crawler(self, url: str, user_id: int) -> DownloadResult:
        """Direct video extraction using Meta crawler headers (ultra-fast CDN download)."""
        import aiohttp

        result = DownloadResult()
        user_dir = file_manager.create_user_temp_dir(user_id)
        fb_headers = {
            "User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        try:
            async with aiohttp.ClientSession(headers=fb_headers) as session:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                    if resp.status != 200:
                        return result
                    html_text = await resp.text(errors="replace")

                    # Extract video URL
                    og_video = re.search(
                        r'property=[\"\']og:video(?::secure_url)?[\"\']\s+content=[\"\']([^\"\']+)[\"\']',
                        html_text,
                    )
                    video_url = None
                    if og_video:
                        video_url = og_video.group(1).replace("&amp;", "&")
                    else:
                        vids = re.findall(r'https://scontent[^\s\"\'<>\\)]+\.mp4[^\s\"\'<>\\)]*', html_text)
                        if vids:
                            video_url = vids[0].replace("&amp;", "&").replace(r"\/", "/")

                    title_m = re.search(r'property=[\"\']og:title[\"\']\s+content=[\"\']([^\"\']+)[\"\']', html_text)
                    if title_m:
                        result.title = title_m.group(1)

                    if video_url:
                        output_path = user_dir / f"ig_{hash(url) & 0xFFFFFFFF}.mp4"
                        async with session.get(video_url, timeout=aiohttp.ClientTimeout(total=35)) as vresp:
                            if vresp.status == 200:
                                ok = await self._save_stream(vresp, output_path, result)
                                if ok:
                                    result.media_type = "video"
                                    logger.info(f"Downloaded Instagram video via Meta crawler: {output_path.name}, size={result.filesize}")
                                    return result
        except Exception as e:
            logger.debug(f"Meta crawler extraction failed for {url}: {e}")

        return result

    async def _download_with_instaloader(self, url: str, user_id: int) -> DownloadResult:
        """Download Instagram video via Instaloader Python library."""
        import aiohttp

        result = DownloadResult()
        m = re.search(r"/(?:reel|reels|p|tv)/([A-Za-z0-9_-]+)", url)
        if not m:
            return result
        shortcode = m.group(1)
        user_dir = file_manager.create_user_temp_dir(user_id)

        def _fetch():
            import instaloader
            L = instaloader.Instaloader(
                download_pictures=False,
                download_videos=False,
                download_video_thumbnails=False,
                download_geotags=False,
                download_comments=False,
                save_metadata=False,
            )
            post = instaloader.Post.from_shortcode(L.context, shortcode)
            return {
                "is_video": post.is_video,
                "video_url": post.video_url if post.is_video else None,
                "title": post.title or post.caption or "",
            }

        try:
            info = await asyncio.to_thread(_fetch)
            if info.get("is_video") and info.get("video_url"):
                video_url = info["video_url"]
                output_path = user_dir / f"ig_{shortcode}.mp4"
                headers = {"User-Agent": "Mozilla/5.0"}
                async with aiohttp.ClientSession(headers=headers) as session:
                    async with session.get(video_url, timeout=aiohttp.ClientTimeout(total=35)) as resp:
                        if resp.status == 200:
                            ok = await self._save_stream(resp, output_path, result)
                            if ok:
                                result.media_type = "video"
                                result.title = info.get("title", "")
                                logger.info(f"Downloaded Instagram video via Instaloader: {output_path.name}")
                                return result
        except Exception as e:
            logger.debug(f"Instaloader failed for {shortcode}: {e}")

        return result

    async def _save_stream(self, resp, output_path: Path, result: DownloadResult) -> bool:
        """Stream HTTP response to file while enforcing max video size."""
        max_bytes = config.file_limit.max_video_size_bytes
        downloaded = 0
        with open(output_path, "wb") as f:
            async for chunk in resp.content.iter_chunked(16384):
                downloaded += len(chunk)
                if downloaded > max_bytes:
                    result.error = "file_too_large"
                    result.filesize = downloaded
                    f.close()
                    await file_manager.cleanup_file(output_path)
                    return False
                f.write(chunk)

        file_size = file_manager.get_file_size(output_path)
        if file_size < 1024:
            await file_manager.cleanup_file(output_path)
            return False

        result.success = True
        result.file_path = output_path
        result.filesize = file_size
        return True

    async def _download_with_rapidapi(self, url: str, user_id: int) -> DownloadResult:
        """Fallback: download videos, photos, or carousels using RapidAPI Instagram downloader."""
        import aiohttp

        result = DownloadResult()
        user_dir = file_manager.create_user_temp_dir(user_id)

        api_url = "https://instagram-downloader-download-instagram-videos-stories1.p.rapidapi.com/"
        headers = {
            "x-rapidapi-key": self._rapidapi_key,
            "x-rapidapi-host": "instagram-downloader-download-instagram-videos-stories1.p.rapidapi.com",
        }
        params = {"url": url}

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    api_url, headers=headers, params=params, timeout=aiohttp.ClientTimeout(total=30)
                ) as resp:
                    if resp.status != 200:
                        result.error = f"RapidAPI returned status {resp.status}"
                        return result

                    data = await resp.json()

                media_items: list[tuple[str, bool]] = []  # (url, is_video)
                if isinstance(data, list):
                    for item in data:
                        if isinstance(item, dict) and item.get("url"):
                            t_str = str(item.get("type", "")).lower()
                            is_vid = "video" in t_str or ".mp4" in item["url"].lower()
                            media_items.append((item["url"], is_vid))
                elif isinstance(data, dict):
                    raw_media = data.get("media")
                    if isinstance(raw_media, list):
                        for m_url in raw_media:
                            if isinstance(m_url, str):
                                media_items.append((m_url, ".mp4" in m_url.lower()))
                            elif isinstance(m_url, dict) and m_url.get("url"):
                                media_items.append((m_url["url"], "video" in str(m_url.get("type", "")).lower() or ".mp4" in m_url["url"].lower()))
                    elif isinstance(raw_media, str):
                        t_str = str(data.get("Type", "") or data.get("type", "")).lower()
                        is_vid = "video" in t_str or ".mp4" in raw_media.lower()
                        media_items.append((raw_media, is_vid))
                    else:
                        single_url = data.get("url") or data.get("video_url") or data.get("image_url")
                        if single_url:
                            is_vid = ".mp4" in single_url.lower() or bool(data.get("video_url"))
                            media_items.append((single_url, is_vid))

                if not media_items:
                    result.error = "No media URL in RapidAPI response."
                    return result

                # Single video
                if len(media_items) == 1 and media_items[0][1]:
                    output_path = user_dir / f"rapid_{hash(url) & 0xFFFFFFFF}.mp4"
                    async with session.get(
                        media_items[0][0], timeout=aiohttp.ClientTimeout(total=120)
                    ) as video_resp:
                        if video_resp.status != 200:
                            result.error = "Failed to download video from URL."
                            return result
                        ok = await self._save_stream(video_resp, output_path, result)
                        if ok:
                            result.media_type = "video"
                        elif not result.error:
                            result.error = "Empty file downloaded."
                        return result

                # Single photo or Carousel album (photos/videos)
                downloaded_paths: list[Path] = []
                for idx, (m_url, is_vid) in enumerate(media_items[:10]):
                    ext = "mp4" if is_vid else "jpg"
                    out_path = user_dir / f"rapid_{idx + 1}.{ext}"
                    async with session.get(m_url, timeout=aiohttp.ClientTimeout(total=40)) as m_resp:
                        if m_resp.status == 200:
                            content = await m_resp.read()
                            if len(content) > 1024:
                                out_path.write_bytes(content)
                                downloaded_paths.append(out_path)

                if not downloaded_paths:
                    result.error = "Failed to download media from RapidAPI."
                    return result

                result.success = True
                if len(downloaded_paths) == 1:
                    result.media_type = "video" if media_items[0][1] else "photo"
                    result.file_path = downloaded_paths[0]
                    result.filesize = downloaded_paths[0].stat().st_size
                else:
                    result.media_type = "album"
                    result.media_files = downloaded_paths
                    result.file_path = downloaded_paths[0]
                    result.filesize = sum(p.stat().st_size for p in downloaded_paths)
                return result

        except asyncio.TimeoutError:
            result.error = "RapidAPI download timed out."
        except Exception as e:
            result.error = str(e)

        return result

    async def _download_post_photos(self, url: str, user_id: int) -> DownloadResult:
        """Download 100% full original uncropped photos from an Instagram post (single or carousel)."""
        if "/reel/" in url or "/reels/" in url or "/tv/" in url:
            return DownloadResult(error="Not a photo post")

        import aiohttp
        import urllib.parse

        result = DownloadResult()
        user_dir = file_manager.create_user_temp_dir(user_id)
        image_urls = []

        # 1. Primary: yt-dlp InstagramIE metadata extraction (extracts 100% full uncropped 9:16 / original resolution)
        try:
            import yt_dlp
            from yt_dlp.extractor.instagram import InstagramIE

            def _fetch_ytdlp_photos():
                opts = {"quiet": True}
                if self._proxy_url:
                    opts["proxy"] = self._proxy_url
                ydl = yt_dlp.YoutubeDL(opts)
                ie = InstagramIE(ydl)
                return ie._real_extract(url)

            info = await asyncio.to_thread(_fetch_ytdlp_photos)
            if info:
                # If this post is a single video, don't treat it as a photo post
                if info.get("_type") != "playlist" and (
                    info.get("ext") in ("mp4", "mov", "webm")
                    or info.get("vcodec") not in (None, "none")
                ):
                    return DownloadResult(error="Post is a video, not a photo")

                entries = info.get("entries") if (info.get("_type") == "playlist" or "entries" in info) else [info]
                for entry in entries:
                    if not entry:
                        continue
                    # Skip video elements in carousel
                    if entry.get("vcodec") not in (None, "none") and entry.get("ext") in ("mp4", "mov", "webm"):
                        continue
                    thumbs = entry.get("thumbnails") or []
                    # Strictly filter out square cropped thumbnails (stp=c0... or /c0...)
                    uncropped = [
                        t for t in thumbs
                        if "stp=c" not in (t.get("url") or "") and "/c0." not in (t.get("url") or "")
                    ]
                    target_thumbs = uncropped if uncropped else thumbs
                    if target_thumbs:
                        # Last candidate is highest resolution uncropped original (e.g. 3024x4032)
                        best_candidate = target_thumbs[-1]
                        u = best_candidate.get("url")
                        if u and u not in image_urls:
                            image_urls.append(u)
                    elif entry.get("url"):
                        u = entry.get("url")
                        if u and u not in image_urls:
                            image_urls.append(u)

                if info.get("title"):
                    result.title = info.get("title")
                if info.get("uploader"):
                    result.artist = info.get("uploader")
                if image_urls:
                    logger.info(f"yt-dlp extracted {len(image_urls)} 100% full uncropped photo(s) for {url}")
        except Exception as e:
            logger.debug(f"yt-dlp photo extraction skipped: {e}")

        # 2. Fallback: Instaloader extracts 100% original uncropped display_url for posts & carousels
        if not image_urls:
            m = re.search(r"/(?:reel|reels|p|tv)/([A-Za-z0-9_-]+)", url)
            if m:
                shortcode = m.group(1)

                def _fetch_instaloader_photos():
                    import instaloader
                    L = instaloader.Instaloader(
                        download_pictures=False,
                        download_videos=False,
                        download_video_thumbnails=False,
                        download_geotags=False,
                        download_comments=False,
                        save_metadata=False,
                    )
                    post = instaloader.Post.from_shortcode(L.context, shortcode)
                    urls = []
                    if post.typename == "GraphSidecar":
                        for node in post.get_sidecar_nodes():
                            if not node.is_video and node.display_url:
                                urls.append(node.display_url)
                    elif not post.is_video and post.url:
                        urls.append(post.url)
                    return urls, post.title or post.caption or "", post.owner_username or ""

                try:
                    il_urls, il_title, il_artist = await asyncio.to_thread(_fetch_instaloader_photos)
                    if il_urls:
                        image_urls = il_urls
                        if il_title:
                            result.title = il_title
                        if il_artist:
                            result.artist = il_artist
                        logger.info(f"Instaloader extracted {len(image_urls)} original photo(s) for {shortcode}")
                except Exception as e:
                    logger.debug(f"Instaloader photo extraction skipped for {shortcode}: {e}")

        # 3. Fallback: Meta link crawler (strictly uncropped display_url and display_resources)
        if not image_urls:
            try:
                fb_headers = {
                    "User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en-US,en;q=0.9",
                }
                async with aiohttp.ClientSession(headers=fb_headers) as session:
                    async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                        if resp.status == 200:
                            text = await resp.text(errors="replace")

                            # Look for uncropped display_url in JSON embedded in page
                            for dm in re.finditer(r'"display_url"\s*:\s*"([^"]+)"', text):
                                img = dm.group(1).replace(r"\/", "/").replace(r"\u0026", "&").replace("&amp;", "&")
                                if "stp=c0." not in img and "/c0." not in img and img not in image_urls:
                                    image_urls.append(img)

                            # Look for display_resources (take highest resolution)
                            if not image_urls:
                                for rm in re.finditer(r'"display_resources"\s*:\s*\[([^\]]+)\]', text):
                                    srcs = re.findall(r'"src"\s*:\s*"([^"]+)"', rm.group(1))
                                    if srcs:
                                        best_src = srcs[-1].replace(r"\/", "/").replace(r"\u0026", "&").replace("&amp;", "&")
                                        if "stp=c0." not in best_src and "/c0." not in best_src and best_src not in image_urls:
                                            image_urls.append(best_src)
            except Exception as e:
                logger.debug(f"Meta crawler photo check failed for {url}: {e}")

        # 4. Fallback: RapidAPI if configured
        if not image_urls and self._rapidapi_key:
            try:
                r_result = await self._download_with_rapidapi(url, user_id)
                if r_result.success:
                    return r_result
            except Exception as e:
                logger.debug(f"RapidAPI fallback failed for {url}: {e}")

        if not image_urls:
            result.error = "No photos found in post."
            return result

        # Download found images in original full quality (max 10 for Telegram media group)
        downloaded_paths = []
        async with aiohttp.ClientSession() as session:
            for idx, img_url in enumerate(image_urls[:10]):
                try:
                    img_path = user_dir / f"ig_photo_{idx + 1}.jpg"
                    async with session.get(img_url, timeout=aiohttp.ClientTimeout(total=20)) as img_resp:
                        if img_resp.status == 200:
                            with open(img_path, "wb") as f:
                                async for chunk in img_resp.content.iter_chunked(16384):
                                    f.write(chunk)
                            if img_path.exists() and img_path.stat().st_size > 1024:
                                downloaded_paths.append(img_path)
                except Exception as e:
                    logger.debug(f"Failed downloading image {idx}: {e}")

        if not downloaded_paths:
            result.error = "Failed to download photos."
            return result

        result.success = True
        if len(downloaded_paths) == 1:
            result.media_type = "photo"
            result.file_path = downloaded_paths[0]
            result.filesize = downloaded_paths[0].stat().st_size
        else:
            result.media_type = "album"
            result.media_files = downloaded_paths
            result.file_path = downloaded_paths[0]
            result.filesize = sum(p.stat().st_size for p in downloaded_paths)

        logger.info(f"Downloaded {len(downloaded_paths)} full uncropped 9:16/original photo(s) from Instagram post: {url}")
        return result


instagram_downloader = InstagramDownloader()
