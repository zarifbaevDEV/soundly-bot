"""Instagram content downloader service using yt-dlp and proxy fallbacks."""

import asyncio
import logging
import re
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from bot.config import config
from bot.utils.file_manager import file_manager

logger = logging.getLogger(__name__)


@dataclass
class DownloadResult:
    """Result of an Instagram download operation."""
    success: bool = False
    file_path: Optional[Path] = None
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

    async def download_video(self, url: str, user_id: int) -> DownloadResult:
        """
        Download an Instagram video.

        Resolves /share/ links to actual /reel/ or /p/ URLs first,
        then tries yt-dlp, followed by kkinstagram/eeinstagram proxies if
        datacenter IP is rate-limited (HTTP 429) or login-walled.
        """
        result = DownloadResult()

        # Resolve redirects (e.g., /share/... -> /reel/SHORTCODE/)
        resolved_url = await self._resolve_url(url)

        if "/share/" in resolved_url or "/s/" in resolved_url:
            logger.warning(f"Could not resolve Instagram share URL: {url}")
            result.error = "Could not resolve share link."
            return result

        # 1. Try yt-dlp (fastest when IP is not 429'd, also extracts music metadata)
        try:
            result = await self._download_with_ytdlp(resolved_url, user_id)
            if result.success:
                return result
        except Exception as e:
            logger.warning(f"yt-dlp download failed for {resolved_url}: {e}")

        # 2. Fallback: Try proxy mirrors (kkinstagram / eeinstagram) — bypasses Railway 429
        try:
            proxy_result = await self._download_with_proxy(resolved_url, user_id)
            if proxy_result.success:
                return proxy_result
            if proxy_result.error == "file_too_large":
                return proxy_result
        except Exception as e:
            logger.warning(f"Proxy download failed for {resolved_url}: {e}")

        # 3. Fallback: Try RapidAPI if configured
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

    async def _resolve_url(self, url: str) -> str:
        """Resolve short/share Instagram URLs to full canonical /reel/ or /p/ URLs."""
        if "/share/" not in url and "/s/" not in url:
            canonical = _extract_canonical_instagram_url(url)
            return canonical or url

        import aiohttp

        # 1. Meta link-preview crawler (og:url)
        try:
            fb_headers = {
                "User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            }
            async with aiohttp.ClientSession(headers=fb_headers) as s:
                async with s.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                    if resp.status == 200:
                        text = await resp.text(errors="replace")
                        og_match = re.search(
                            r"property=[\"']og:url[\"']\s+content=[\"']([^\"']+)[\"']",
                            text,
                        )
                        if og_match:
                            canonical = _extract_canonical_instagram_url(og_match.group(1))
                            if canonical:
                                logger.info(f"Resolved share link via og:url: {url} -> {canonical}")
                                return canonical
        except Exception as e:
            logger.info(f"fb crawler resolve failed for {url}: {e}")

        # 2. Mobile User-Agent Location header / login 'next' parameter
        try:
            headers = {
                "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4_1 like Mac OS X) AppleWebKit/605.1.15",
            }
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                    loc = resp.headers.get("Location")
                    if loc:
                        if "next=" in loc:
                            qs = urllib.parse.parse_qs(urllib.parse.urlparse(loc).query)
                            next_val = qs.get("next", [""])[0]
                            canonical = _extract_canonical_instagram_url(next_val)
                            if canonical:
                                logger.info(f"Resolved share link via next param: {url} -> {canonical}")
                                return canonical
                        canonical = _extract_canonical_instagram_url(loc)
                        if canonical:
                            logger.info(f"Resolved share link via Location: {url} -> {canonical}")
                            return canonical
        except Exception as e:
            logger.info(f"Location resolve failed for {url}: {e}")

        # 3. Microlink cloud resolver (immune to Railway datacenter IP 429)
        try:
            api_url = f"https://api.microlink.io/?url={urllib.parse.quote(url, safe='')}"
            async with aiohttp.ClientSession() as s:
                async with s.get(api_url, timeout=aiohttp.ClientTimeout(total=12)) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        target = (data.get("data") or {}).get("url", "")
                        canonical = _extract_canonical_instagram_url(target)
                        if canonical:
                            logger.info(f"Resolved share link via Microlink: {url} -> {canonical}")
                            return canonical
        except Exception as e:
            logger.info(f"Microlink resolve failed for {url}: {e}")

        return url

    async def _download_with_ytdlp(self, url: str, user_id: int) -> DownloadResult:
        """Download using yt_dlp Python API in a thread."""
        import yt_dlp

        result = DownloadResult()
        user_dir = file_manager.create_user_temp_dir(user_id)
        output_template = str(user_dir / "%(id)s.%(ext)s")

        ydl_opts = {
            "format": "best",
            "outtmpl": output_template,
            "quiet": True,
            "no_warnings": True,
            "max_filesize": config.file_limit.max_video_size_bytes,
            "http_headers": {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/123.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "en-US,en;q=0.9",
            },
        }

        def _do_download():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                return ydl.extract_info(url, download=True)

        try:
            info = await asyncio.to_thread(_do_download)
            if not info:
                result.error = "No info extracted."
                return result

            video_id = info.get("id", "")
            ext = info.get("ext", "mp4")
            downloaded_file = user_dir / f"{video_id}.{ext}"

            if not downloaded_file.exists():
                downloaded_file = user_dir / f"{video_id}.mp4"

            if not downloaded_file.exists():
                for f in user_dir.iterdir():
                    if f.suffix in (".mp4", ".mkv", ".webm") and f.is_file():
                        downloaded_file = f
                        break

            if not downloaded_file or not downloaded_file.exists():
                result.error = "Downloaded file not found."
                return result

            file_size = file_manager.get_file_size(downloaded_file)
            if file_size > config.file_limit.max_video_size_bytes:
                result.error = "file_too_large"
                result.filesize = file_size
                await file_manager.cleanup_file(downloaded_file)
                return result

            result.success = True
            result.file_path = downloaded_file
            result.title = info.get("title", "")
            result.track = info.get("track")
            result.artist = info.get("artist")
            result.duration = info.get("duration")
            result.width = info.get("width")
            result.height = info.get("height")
            result.filesize = file_size

            logger.info(
                f"Downloaded Instagram video via yt-dlp: {downloaded_file.name}, "
                f"size={file_size}, duration={result.duration}"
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

    async def _download_with_proxy(self, url: str, user_id: int) -> DownloadResult:
        """Fallback: download via kkinstagram.com or eeinstagram.com proxy mirrors."""
        import aiohttp

        result = DownloadResult()
        user_dir = file_manager.create_user_temp_dir(user_id)
        headers = {"User-Agent": "TelegramBot (like TwitterBot)"}

        # 1. Try kkinstagram (redirects straight to video/mp4 on scontent.cdninstagram.com)
        kk_url = re.sub(r"https?://(?:www\.|m\.)?instagram\.com", "https://www.kkinstagram.com", url)
        output_path = user_dir / f"ig_{hash(url) & 0xFFFFFFFF}.mp4"

        try:
            async with aiohttp.ClientSession(headers=headers) as session:
                async with session.get(kk_url, timeout=aiohttp.ClientTimeout(total=45)) as resp:
                    ct = resp.headers.get("Content-Type", "").lower()
                    if resp.status == 200 and "video" in ct:
                        ok = await self._save_stream(resp, output_path, result)
                        if ok:
                            logger.info(f"Downloaded Instagram video via kkinstagram: {output_path.name}, size={result.filesize}")
                            return result
                        if result.error == "file_too_large":
                            return result
        except Exception as e:
            logger.info(f"kkinstagram failed for {url}: {e}")

        # 2. Try eeinstagram (returns HTML with og:video meta tag)
        ee_url = re.sub(r"https?://(?:www\.|m\.)?instagram\.com", "https://www.eeinstagram.com", url)
        try:
            async with aiohttp.ClientSession(headers=headers) as session:
                async with session.get(ee_url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                    if resp.status == 200:
                        html_text = await resp.text(errors="replace")
                        m = re.search(
                            r"property=[\"']og:video(?::secure_url)?[\"']\s+content=[\"']([^\"']+)[\"']",
                            html_text,
                        )
                        if m:
                            video_src = m.group(1)
                            if video_src.startswith("/"):
                                video_src = f"https://www.eeinstagram.com{video_src}"
                            async with session.get(video_src, timeout=aiohttp.ClientTimeout(total=45)) as vresp:
                                if vresp.status == 200:
                                    ok = await self._save_stream(vresp, output_path, result)
                                    if ok:
                                        logger.info(f"Downloaded Instagram video via eeinstagram: {output_path.name}, size={result.filesize}")
                                        return result
        except Exception as e:
            logger.info(f"eeinstagram failed for {url}: {e}")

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
        """Fallback: download using RapidAPI Instagram downloader."""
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

                video_url = None
                if isinstance(data, list) and data:
                    video_url = data[0].get("url")
                elif isinstance(data, dict):
                    video_url = data.get("url") or data.get("video_url")

                if not video_url:
                    result.error = "No video URL in RapidAPI response."
                    return result

                output_path = user_dir / f"rapid_{hash(url) & 0xFFFFFFFF}.mp4"
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        video_url, timeout=aiohttp.ClientTimeout(total=120)
                    ) as video_resp:
                        if video_resp.status != 200:
                            result.error = "Failed to download video from URL."
                            return result

                        ok = await self._save_stream(video_resp, output_path, result)
                        if not ok and not result.error:
                            result.error = "Empty file downloaded."

        except asyncio.TimeoutError:
            result.error = "RapidAPI download timed out."
        except Exception as e:
            result.error = str(e)

        return result


instagram_downloader = InstagramDownloader()
