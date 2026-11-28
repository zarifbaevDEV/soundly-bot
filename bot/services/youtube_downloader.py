"""YouTube audio downloader — downloads audio from YouTube using yt-dlp."""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from bot.utils.file_manager import file_manager

logger = logging.getLogger(__name__)


@dataclass
class YouTubeTrack:
    """A YouTube search result track."""
    id: str = ""
    title: str = ""
    artist: str = ""
    duration_seconds: int = 0
    duration_formatted: str = ""
    url: str = ""
    thumbnail_url: str = ""


@dataclass
class AudioDownloadResult:
    """Result of an audio download operation."""
    success: bool = False
    file_path: Optional[Path] = None
    title: str = ""
    artist: str = ""
    duration: int = 0
    filesize: int = 0
    error: Optional[str] = None


class YouTubeAudioDownloader:
    """Downloads audio from YouTube as MP3 using yt-dlp."""

    async def search_tracks(self, query: str, max_results: int = 5) -> List[YouTubeTrack]:
        """
        Search YouTube (with SoundCloud fallback) for tracks matching the query.

        Returns list of YouTubeTrack results.
        """
        # Fetch extra candidates on YouTube so filtering Shorts/channels still leaves max_results
        fetch_count = max(max_results * 3, 15)
        # Search for music: if query is short and has no music keywords, add "song" as alternative search
        is_generic_query = len(query.split()) <= 2 and not any(
            w in query.lower() for w in ("music", "song", "audio", "remix", "trek", "qo'shiq", "official", "klip", "video")
        )

        tracks = await self._search_source(f"ytsearch{fetch_count}:{query}", max_results)

        # If generic search gave non-music or few tracks, try with music keywords
        if is_generic_query:
            music_tracks = await self._search_source(f"ytsearch{fetch_count}:{query} music song", max_results)
            # Combine prioritizing tracks that look like real music (artist - title or music channels)
            combined = []
            seen = set()
            for t in music_tracks + tracks:
                if t.id not in seen:
                    # Filter out obvious vehicle/tech reviews
                    t_lower = t.title.lower()
                    if any(bad in t_lower for bad in ("porsche", "review", "suv", "unboxing", "specs", "walkaround", "test drive", "crash test")):
                        continue
                    seen.add(t.id)
                    combined.append(t)
            if combined:
                tracks = combined[:max_results]

        if not tracks and "audio" not in query.lower():
            logger.info(f"Trying broader YouTube search for '{query} audio'...")
            tracks = await self._search_source(f"ytsearch{max_results + 3}:{query} audio", max_results)

        if not tracks:
            logger.info(f"YouTube returned 0 tracks for '{query}', trying SoundCloud fallback...")
            tracks = await self._search_source(f"scsearch{max_results + 3}:{query}", max_results)

        logger.info(f"Music search '{query}': found {len(tracks)} tracks")
        return tracks

    async def _search_source(self, search_expr: str, max_results: int) -> List[YouTubeTrack]:
        """Run yt-dlp flat-playlist search for a given search expression."""
        cmd = [
            "yt-dlp",
            "--dump-json",
            "--no-download",
            "--no-warnings",
            "--flat-playlist",
            search_expr,
        ]

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=25)

            if process.returncode != 0:
                logger.warning(f"yt-dlp search failed ({search_expr}): {stderr.decode('utf-8', errors='replace')[:200]}")
                return []

            tracks = []
            long_tracks = []
            seen_ids = set()
            for line in stdout.decode("utf-8", errors="replace").strip().split("\n"):
                line = line.strip()
                if not line:
                    continue
                try:
                    data = json.loads(line)

                    # Skip channels/playlists/tabs
                    if data.get("_type") == "playlist" or data.get("ie_key") == "YoutubeTab":
                        continue

                    track_id = str(data.get("id") or "")
                    if not track_id or track_id in seen_ids:
                        continue
                    seen_ids.add(track_id)

                    raw_duration = data.get("duration")
                    duration = int(raw_duration) if raw_duration is not None else 0

                    # Skip very short clips (< 15s Shorts) only when duration is known
                    if 0 < duration < 15:
                        continue

                    track_url = data.get("webpage_url") or data.get("url") or f"https://www.youtube.com/watch?v={track_id}"
                    track = YouTubeTrack(
                        id=track_id,
                        title=data.get("title") or "Unknown",
                        artist=data.get("uploader") or data.get("channel") or "Unknown",
                        duration_seconds=duration,
                        duration_formatted=self._format_duration(duration) if duration > 0 else "?:??",
                        url=track_url,
                        thumbnail_url=data.get("thumbnail", ""),
                    )
                    # Prefer normal-length tracks (<= 20 min) so Telegram 50MB limit isn't exceeded
                    if duration > 1200:
                        long_tracks.append(track)
                    else:
                        tracks.append(track)
                        if len(tracks) >= max_results:
                            break
                except (json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
                    logger.debug(f"Failed to parse yt-dlp result: {e}")
                    continue

            if len(tracks) < max_results and long_tracks:
                tracks.extend(long_tracks[: max_results - len(tracks)])

            return tracks

        except asyncio.TimeoutError:
            logger.warning(f"Search timed out: {search_expr}")
            return []
        except Exception as e:
            logger.error(f"Search error ({search_expr}): {e}")
            return []

    async def download_audio(self, youtube_url: str, user_id: int) -> AudioDownloadResult:
        """
        Download audio from a YouTube URL as MP3.

        Returns AudioDownloadResult with the file path.
        """
        result = AudioDownloadResult()
        user_dir = file_manager.create_user_temp_dir(user_id)
        output_template = str(user_dir / "%(id)s.%(ext)s")

        cmd = [
            "yt-dlp",
            "--no-warnings",
            "--no-playlist",
            "-f", "bestaudio/best",
            "-x",
            "--audio-format", "mp3",
            "--audio-quality", "5",
            "--add-metadata",
            # Output
            "--output", output_template,
            "--print-json",
            "--no-simulate",
            youtube_url,
        ]

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=120)

            if process.returncode != 0:
                stderr_text = stderr.decode("utf-8", errors="replace")
                result.error = f"yt-dlp download failed: {stderr_text[:200]}"
                logger.warning(result.error)
                return result

            # Parse JSON output to get file info
            info = {}
            for line in stdout.decode("utf-8", errors="replace").strip().split("\n"):
                line = line.strip()
                if line.startswith("{"):
                    try:
                        info = json.loads(line)
                    except json.JSONDecodeError:
                        continue

            # Find the downloaded MP3 file
            video_id = info.get("id", "audio")
            mp3_path = user_dir / f"{video_id}.mp3"

            # If not found by ID, search for any .mp3 in the directory
            if not mp3_path.exists():
                for f in user_dir.iterdir():
                    if f.suffix == ".mp3":
                        mp3_path = f
                        break

            if not mp3_path.exists():
                result.error = "Downloaded audio file not found."
                return result

            file_size = mp3_path.stat().st_size

            # Telegram limit: 50 MB
            if file_size > 50 * 1024 * 1024:
                result.error = "Audio file too large for Telegram."
                await file_manager.cleanup_file(mp3_path)
                return result

            result.success = True
            result.file_path = mp3_path
            result.title = info.get("title", "Unknown")
            result.artist = info.get("uploader", info.get("channel", "Unknown"))
            result.duration = int(info.get("duration") or 0)
            result.filesize = file_size

            logger.info(
                f"Audio downloaded: {result.title} by {result.artist}, "
                f"size={file_size}, duration={result.duration}s"
            )

        except asyncio.TimeoutError:
            result.error = "Audio download timed out."
        except Exception as e:
            result.error = str(e)
            logger.error(f"Audio download error: {e}")

        return result

    @staticmethod
    def _format_duration(seconds: int) -> str:
        """Format seconds into M:SS format."""
        if seconds <= 0:
            return "0:00"
        m = seconds // 60
        s = seconds % 60
        return f"{m}:{s:02d}"


youtube_downloader = YouTubeAudioDownloader()
