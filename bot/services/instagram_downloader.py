"""Instagram content downloader service using yt-dlp."""

import asyncio
import logging
import re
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


class InstagramDownloader:
    """Downloads Instagram videos using yt-dlp for reliability."""

    def __init__(self):
        self._rapidapi_key = config.instagram.rapidapi_key

    async def download_video(self, url: str, user_id: int) -> DownloadResult:
        """
        Download an Instagram video.

        Resolves /share/ links to actual /reel/ or /p/ URLs first,
        then uses yt-dlp with FFmpeg integration.
        """
        result = DownloadResult()

        # Resolve redirects (e.g., /share/... -> /reel/SHORTCODE/)
        resolved_url = await self._resolve_url(url)

        # Try yt-dlp
        try:
            result = await self._download_with_ytdlp(resolved_url, user_id)
            if result.success:
                return result
        except Exception as e:
            logger.warning(f"yt-dlp download failed for {resolved_url}: {e}")

        # Fallback: Try RapidAPI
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
            # If already reel/p, clean query parameters
            m = re.search(r"(https?://(?:www\.)?instagram\.com/(?:[A-Za-z0-9_.]+/)?(?:reels?|p|tv)/[A-Za-z0-9_-]+)", url)
            if m:
                return f"{m.group(1)}/"
            return url

        import aiohttp
        import urllib.parse

        # 1. First method: facebookexternalhit crawler (Meta's link preview crawler gets og:url cleanly without login wall)
        try:
            fb_headers = {
                "User-Agent": "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            }
            async with aiohttp.ClientSession(headers=fb_headers) as s:
                async with s.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                    text = await resp.text(errors="replace")
                    og_match = re.search(r"property=[\"\']og:url[\"\']\s+content=[\"\']([^\'\"]+)[\"\']", text)
                    if og_match:
                        target = og_match.group(1)
                        sm = re.search(r"/(?:reel|reels|p)/([A-Za-z0-9_-]+)", target)
                        if sm:
                            resolved = f"https://www.instagram.com/reel/{sm.group(1)}/"
                            logger.info(f"Resolved Instagram share link via og:url: {url} -> {resolved}")
                            return resolved
        except Exception as e:
            logger.debug(f"fb crawler resolve failed for {url}: {e}")

        # 2. Second method: Mobile User-Agent with allow_redirects=False (302 Location header)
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
                            sm = re.search(r"/(?:reel|reels|p)/([A-Za-z0-9_-]+)", next_val)
                            if sm:
                                resolved = f"https://www.instagram.com/reel/{sm.group(1)}/"
                                logger.info(f"Resolved Instagram share link via next param: {url} -> {resolved}")
                                return resolved
                        sm = re.search(r"/(?:reel|reels|p)/([A-Za-z0-9_-]+)", loc)
                        if sm:
                            resolved = f"https://www.instagram.com/reel/{sm.group(1)}/"
                            logger.info(f"Resolved Instagram share link via Location header: {url} -> {resolved}")
                            return resolved

                # 3. Third method: Follow redirect, check if final url or accounts/login
                async with s.get(url, allow_redirects=True, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    resolved = str(resp.url)
                    if "accounts/login" in resolved:
                        qs = urllib.parse.parse_qs(urllib.parse.urlparse(resolved).query)
                        next_param = qs.get("next", [""])[0]
                        sm = re.search(r"/(?:reel|reels|p)/([A-Za-z0-9_-]+)", next_param)
                        if sm:
                            res = f"https://www.instagram.com/reel/{sm.group(1)}/"
                            logger.info(f"Resolved Instagram share link via redirect next: {url} -> {res}")
                            return res
                    else:
                        sm = re.search(r"/(?:reel|reels|p)/([A-Za-z0-9_-]+)", resolved)
                        if sm:
                            res = f"https://www.instagram.com/reel/{sm.group(1)}/"
                            return res
        except Exception as e:
            logger.debug(f"URL resolve failed for {url}: {e}")

        return url

    async def _download_with_ytdlp(self, url: str, user_id: int) -> DownloadResult:
        """Download using yt_dlp Python API in a thread for maximum reliability."""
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
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36",
                "Accept-Language": "en-US,en;q=0.9",
            },
        }

        def _do_download():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                return info

        try:
            info = await asyncio.to_thread(_do_download)
            if not info:
                result.error = "No info extracted."
                return result

            # Find the downloaded file
            video_id = info.get("id", "")
            ext = info.get("ext", "mp4")
            downloaded_file = user_dir / f"{video_id}.{ext}"

            if not downloaded_file.exists():
                downloaded_file = user_dir / f"{video_id}.mp4"

            if not downloaded_file.exists():
                # Search for any video file in user_dir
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
                f"Downloaded Instagram video: {downloaded_file.name}, "
                f"size={file_size}, duration={result.duration}"
            )
            return result

        except yt_dlp.utils.DownloadError as e:
            err_msg = str(e).lower()
            logger.warning(f"yt-dlp download error for {url}: {e}")
            if "private" in err_msg or "login" in err_msg:
                result.is_private = True
                result.error = "Content is private."
            else:
                result.error = f"yt-dlp failed: {err_msg[:200]}"
            return result
        except Exception as e:
            logger.error(f"Unexpected error downloading {url}: {e}")
            result.error = str(e)
            return result

        except asyncio.TimeoutError:
            result.error = "Download timed out."
        except Exception as e:
            result.error = str(e)

        return result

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

                # Extract video URL from response
                video_url = None
                if isinstance(data, list) and data:
                    video_url = data[0].get("url")
                elif isinstance(data, dict):
                    video_url = data.get("url") or data.get("video_url")

                if not video_url:
                    result.error = "No video URL in RapidAPI response."
                    return result

                # Download the video file
                output_path = user_dir / f"rapid_{hash(url) & 0xFFFFFFFF}.mp4"
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        video_url, timeout=aiohttp.ClientTimeout(total=120)
                    ) as video_resp:
                        if video_resp.status != 200:
                            result.error = "Failed to download video from URL."
                            return result

                        with open(output_path, "wb") as f:
                            async for chunk in video_resp.content.iter_chunked(8192):
                                f.write(chunk)

                file_size = file_manager.get_file_size(output_path)
                if file_size > config.file_limit.max_video_size_bytes:
                    result.error = "file_too_large"
                    result.filesize = file_size
                    await file_manager.cleanup_file(output_path)
                    return result

                result.success = True
                result.file_path = output_path
                result.filesize = file_size

        except asyncio.TimeoutError:
            result.error = "RapidAPI download timed out."
        except Exception as e:
            result.error = str(e)

        return result


instagram_downloader = InstagramDownloader()
