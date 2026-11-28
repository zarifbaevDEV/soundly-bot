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
        """Resolve short/share Instagram URLs to full target URLs."""
        if "/share/" not in url and "/s/" not in url:
            return url
        try:
            import aiohttp
            headers = {
                "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_4_1 like Mac OS X) AppleWebKit/605.1.15",
            }
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url, allow_redirects=True, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                    resolved = str(resp.url)
                    if "instagram.com" in resolved and "/share/" not in resolved:
                        logger.info(f"Resolved Instagram share URL {url} -> {resolved}")
                        return resolved
        except Exception as e:
            logger.debug(f"URL resolve failed for {url}: {e}")
        return url

    async def _download_with_ytdlp(self, url: str, user_id: int) -> DownloadResult:
        """Download using yt-dlp."""
        import os
        import shutil
        import json
        import static_ffmpeg

        static_ffmpeg.add_paths()
        ffmpeg_bin = shutil.which("ffmpeg")
        ffmpeg_dir = os.path.dirname(ffmpeg_bin) if ffmpeg_bin else None

        result = DownloadResult()
        user_dir = file_manager.create_user_temp_dir(user_id)
        output_template = str(user_dir / "%(id)s.%(ext)s")

        cmd = [
            "yt-dlp",
            "--no-warnings",
            "--no-playlist",
            "--merge-output-format", "mp4",
            "-f", "bestvideo+bestaudio/best",
            "--output", output_template,
            "--print-json",
            "--no-simulate",
        ]
        if ffmpeg_dir:
            cmd.extend(["--ffmpeg-location", ffmpeg_dir])
        cmd.append(url)

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                env=os.environ.copy(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=120
            )

            if process.returncode != 0:
                stderr_text = stderr.decode("utf-8", errors="replace")
                if "private" in stderr_text.lower() or "login" in stderr_text.lower():
                    result.is_private = True
                    result.error = "Content is private."
                else:
                    result.error = f"yt-dlp failed: {stderr_text[:200]}"
                return result

            # Parse JSON output
            stdout_text = stdout.decode("utf-8", errors="replace").strip()
            json_lines = [line for line in stdout_text.split("\n") if line.strip().startswith("{")]
            if json_lines:
                info = json.loads(json_lines[-1])
            else:
                info = {}

            # Find video file in user_dir
            downloaded_file = None
            video_files = [f for f in user_dir.iterdir() if f.suffix in (".mp4", ".mkv", ".webm")]
            audio_files = [f for f in user_dir.iterdir() if f.suffix in (".m4a", ".aac", ".opus", ".mp3")]

            # If separated video + audio streams were downloaded without merge, merge them now
            if video_files and audio_files and ffmpeg_bin:
                merged_path = user_dir / "merged_video.mp4"
                merge_cmd = [
                    ffmpeg_bin, "-y",
                    "-i", str(video_files[0]),
                    "-i", str(audio_files[0]),
                    "-c:v", "copy", "-c:a", "aac",
                    str(merged_path),
                ]
                mproc = await asyncio.create_subprocess_exec(
                    *merge_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
                )
                await mproc.communicate()
                if merged_path.exists() and merged_path.stat().st_size > 0:
                    downloaded_file = merged_path

            if not downloaded_file and video_files:
                # Pick the largest video file
                video_files.sort(key=lambda f: f.stat().st_size, reverse=True)
                downloaded_file = video_files[0]

            if not downloaded_file or not downloaded_file.exists():
                result.error = "Downloaded file not found."
                return result

            # Check file size
            file_size = file_manager.get_file_size(downloaded_file)
            if file_size > config.file_limit.max_video_size_bytes:
                result.error = "file_too_large"
                result.filesize = file_size
                await file_manager.cleanup_file(downloaded_file)
                return result

            # Look for thumbnail
            thumb_path = None
            for f in user_dir.iterdir():
                if f.suffix in (".jpg", ".jpeg", ".webp"):
                    thumb_path = f
                    break

            result.success = True
            result.file_path = downloaded_file
            result.thumbnail_path = thumb_path
            result.title = info.get("title", "")
            result.track = info.get("track")
            result.artist = info.get("artist")
            result.duration = info.get("duration")
            result.width = info.get("width")
            result.height = info.get("height")
            result.filesize = file_size

            logger.info(
                f"Downloaded video: {downloaded_file.name}, "
                f"size={file_size}, "
                f"resolution={result.width}x{result.height}"
            )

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
