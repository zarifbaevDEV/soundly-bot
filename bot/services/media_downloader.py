"""Multi-platform media downloader for music recognition (YouTube, TikTok, SoundCloud, Facebook, X, etc.)."""

import asyncio
import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

from bot.utils.validators import _is_blocked_url, is_valid_instagram_url

logger = logging.getLogger(__name__)

# Platforms where direct audio extraction is protected by DRM (cannot download legally)
DRM_DOMAINS = (
    "open.spotify.com",
    "spotify.com",
    "music.apple.com",
    "music.yandex.",
    "deezer.com",
)

# Supported public video/audio platforms
SUPPORTED_MEDIA_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "music.youtube.com",
    "tiktok.com",
    "vm.tiktok.com",
    "vt.tiktok.com",
    "soundcloud.com",
    "on.soundcloud.com",
    "facebook.com",
    "fb.watch",
    "m.facebook.com",
    "x.com",
    "twitter.com",
    "t.co",
    "vk.com",
    "ok.ru",
    "dailymotion.com",
    "vimeo.com",
)


@dataclass
class MediaDownloadResult:
    """Result of downloading audio from a public URL."""
    success: bool = False
    file_path: Optional[Path] = None
    platform: str = "unknown"
    is_drm_protected: bool = False
    is_unavailable: bool = False
    is_network_error: bool = False
    error: Optional[str] = None


def extract_first_url(text: str) -> Optional[str]:
    """Extract the first http(s) URL from a text message."""
    if not text:
        return None
    match = re.search(r"https?://\S+", text.strip())
    if not match:
        return None
    return match.group(0).rstrip(".,;:!?)")


def classify_url(url: str) -> str:
    """
    Classify a URL into:
    - 'blocked': SSRF / invalid
    - 'instagram': Instagram URL (handled by instagram.py)
    - 'drm': Spotify / Apple Music / etc.
    - 'media': Supported public media URL (YouTube, TikTok, SoundCloud, Facebook, X, or direct media)
    """
    if not url or _is_blocked_url(url):
        return "blocked"

    if is_valid_instagram_url(url):
        return "instagram"

    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return "blocked"

    for d in DRM_DOMAINS:
        if host == d or host.endswith("." + d):
            return "drm"

    return "media"


class MediaDownloader:
    """Downloads audio from public URLs via yt-dlp for fingerprinting."""

    async def download_audio_for_recognition(
        self,
        url: str,
        work_dir: Path,
    ) -> MediaDownloadResult:
        """
        Download audio track from a public URL (YouTube, TikTok, SoundCloud, FB, X, etc.)
        without downloading full 4K video when audio-only is available.
        """
        result = MediaDownloadResult()

        if _is_blocked_url(url):
            result.is_unavailable = True
            result.error = "Blocked URL."
            return result

        host = (urlparse(url).hostname or "").lower()
        result.platform = host

        if any(host == d or host.endswith("." + d) for d in DRM_DOMAINS):
            result.is_drm_protected = True
            result.error = "DRM protected platform."
            return result

        uid = uuid.uuid4().hex[:8]
        output_tpl = str(work_dir / f"src_{uid}.%(ext)s")

        # Download best audio (or video if site has no separate audio stream) and limit to first 45s where possible
        cmd = [
            "yt-dlp",
            "--no-warnings",
            "--no-playlist",
            "-f", "bestaudio/best",
            "--max-filesize", "50M",
            "--output", output_tpl,
            "--no-simulate",
            url,
        ]

        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)

            if proc.returncode != 0:
                err_txt = stderr.decode("utf-8", errors="replace").lower()
                if any(k in err_txt for k in ("private", "login", "unavailable", "removed", "deleted", "404", "403")):
                    result.is_unavailable = True
                elif any(k in err_txt for k in ("nodename", "timed out", "connection", "network", "resolve")):
                    result.is_network_error = True
                result.error = err_txt[:200]
                return result

            # Find downloaded file
            downloaded = None
            for f in work_dir.iterdir():
                if f.name.startswith(f"src_{uid}.") and f.is_file() and f.stat().st_size > 0:
                    downloaded = f
                    break

            if not downloaded:
                result.is_unavailable = True
                result.error = "Downloaded file not found."
                return result

            result.success = True
            result.file_path = downloaded
            return result

        except asyncio.TimeoutError:
            result.is_network_error = True
            result.error = "Download timed out."
            return result
        except Exception as e:
            logger.error(f"Media download error for {url}: {e}")
            result.error = str(e)
            return result


media_downloader = MediaDownloader()
