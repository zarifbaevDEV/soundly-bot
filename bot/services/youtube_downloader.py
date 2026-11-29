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

    async def download_audio(
        self,
        youtube_url: str,
        user_id: int,
        fallback_query: Optional[str] = None,
    ) -> AudioDownloadResult:
        """
        Download audio from a YouTube (or SoundCloud) URL as MP3.

        Uses pytubefix (SABR/PoToken-ready), yt-dlp Python API, and SoundCloud
        search fallback so datacenter 403/bot-checks never block downloads.
        """
        user_dir = file_manager.create_user_temp_dir(user_id)

        # 1. If it's a YouTube URL, try pytubefix first (bypasses yt-dlp 403/SABR issues)
        if "youtube.com" in youtube_url or "youtu.be" in youtube_url:
            res = await self._download_with_pytubefix(youtube_url, user_dir)
            if res.success:
                return res

        # 2. Try yt_dlp Python API (works for SoundCloud URLs and YouTube)
        res = await self._download_with_ytdlp_api(youtube_url, user_dir)
        if res.success:
            return res

        # 3. If YouTube failed (e.g. bot check on datacenter IP) and we have a query, try SoundCloud
        if fallback_query and ("youtube.com" in youtube_url or "youtu.be" in youtube_url):
            logger.info(f"YouTube audio failed, trying SoundCloud fallback for '{fallback_query}'")
            sc_res = await self._download_with_ytdlp_api(f"scsearch1:{fallback_query}", user_dir)
            if sc_res.success:
                return sc_res

        return res

    async def _download_with_pytubefix(self, youtube_url: str, user_dir: Path) -> AudioDownloadResult:
        """Download audio stream via pytubefix and convert to MP3 with FFmpeg."""
        result = AudioDownloadResult()
        try:
            from pytubefix import YouTube
        except ImportError:
            result.error = "pytubefix not installed"
            return result

        def _fetch():
            last_err = None
            for client in ("WEB", "ANDROID", "IOS"):
                try:
                    yt = YouTube(youtube_url, client=client)
                    stream = yt.streams.get_audio_only()
                    if not stream:
                        continue
                    out_file = stream.download(output_path=str(user_dir), filename_prefix="ptf_")
                    return Path(out_file), yt.title or "Unknown", yt.author or "Unknown", int(yt.length or 0)
                except Exception as exc:
                    last_err = exc
                    continue
            raise last_err or RuntimeError("No audio stream found")

        try:
            raw_path, title, author, duration = await asyncio.to_thread(_fetch)
            if not raw_path.exists() or raw_path.stat().st_size == 0:
                result.error = "pytubefix produced empty file"
                return result

            # Convert to MP3 if FFmpeg is available (else keep .m4a which Telegram plays natively)
            final_path = raw_path
            if raw_path.suffix.lower() != ".mp3":
                mp3_path = raw_path.with_suffix(".mp3")
                converted = await self._convert_to_mp3(raw_path, mp3_path)
                if converted:
                    await file_manager.cleanup_file(raw_path)
                    final_path = mp3_path

            file_size = final_path.stat().st_size
            if file_size > 50 * 1024 * 1024:
                result.error = "Audio file too large for Telegram."
                await file_manager.cleanup_file(final_path)
                return result

            result.success = True
            result.file_path = final_path
            result.title = title
            result.artist = author
            result.duration = duration
            result.filesize = file_size
            logger.info(f"Audio downloaded (pytubefix): {title} by {author}, size={file_size}")
            return result
        except Exception as e:
            logger.warning(f"pytubefix download failed for {youtube_url}: {e}")
            result.error = str(e)
            return result

    async def _convert_to_mp3(self, src_path: Path, dst_path: Path) -> bool:
        """Convert audio file to MP3 using FFmpeg."""
        import os
        from bot.services.audio_extractor import _get_ffmpeg

        cmd = [
            _get_ffmpeg(), "-y",
            "-i", str(src_path),
            "-vn", "-acodec", "libmp3lame", "-q:a", "4",
            str(dst_path),
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, env=os.environ.copy(),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(proc.communicate(), timeout=60)
            return proc.returncode == 0 and dst_path.exists() and dst_path.stat().st_size > 0
        except Exception as e:
            logger.debug(f"MP3 conversion skipped ({e}), using original format")
            return False

    async def _download_with_ytdlp_api(self, url_or_search: str, user_dir: Path) -> AudioDownloadResult:
        """Download audio using yt_dlp Python API."""
        import yt_dlp
        from bot.services.audio_extractor import _get_ffmpeg

        result = AudioDownloadResult()
        output_template = str(user_dir / "yt_%(id)s.%(ext)s")
        ffmpeg_bin = _get_ffmpeg()

        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": output_template,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }],
        }
        if ffmpeg_bin and ffmpeg_bin != "ffmpeg":
            ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_bin).parent)

        def _do():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                return ydl.extract_info(url_or_search, download=True)

        try:
            info = await asyncio.to_thread(_do)
            if not info:
                result.error = "No info extracted."
                return result
            if "entries" in info and info["entries"]:
                info = info["entries"][0]

            video_id = info.get("id", "audio")
            mp3_path = user_dir / f"yt_{video_id}.mp3"
            if not mp3_path.exists():
                for f in user_dir.iterdir():
                    if f.suffix in (".mp3", ".m4a", ".ogg", ".opus") and f.is_file():
                        mp3_path = f
                        break

            if not mp3_path.exists():
                result.error = "Downloaded audio file not found."
                return result

            file_size = mp3_path.stat().st_size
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
            logger.info(f"Audio downloaded (yt_dlp): {result.title} by {result.artist}, size={file_size}")
            return result
        except Exception as e:
            logger.warning(f"yt_dlp audio download failed for {url_or_search}: {e}")
            result.error = str(e)
            return result

    async def download_video(self, youtube_url: str, user_id: int) -> Optional[Path]:
        """Download YouTube video (<= 720p, <= 50MB) via pytubefix with yt_dlp fallback."""
        user_dir = file_manager.create_user_temp_dir(user_id)

        # 1. Try pytubefix progressive MP4 (fast, bypasses 403)
        try:
            from pytubefix import YouTube

            def _fetch_ptf():
                for client in ("WEB", "ANDROID", "IOS"):
                    try:
                        yt = YouTube(youtube_url, client=client)
                        stream = (
                            yt.streams.filter(progressive=True, file_extension="mp4")
                            .order_by("resolution")
                            .desc()
                            .first()
                        )
                        if stream and (not stream.filesize or stream.filesize <= 50 * 1024 * 1024):
                            return Path(stream.download(output_path=str(user_dir), filename_prefix="vid_"))
                    except Exception:
                        continue
                return None

            ptf_path = await asyncio.to_thread(_fetch_ptf)
            if ptf_path and ptf_path.exists() and ptf_path.stat().st_size > 0:
                return ptf_path
        except Exception as e:
            logger.warning(f"pytubefix video failed for {youtube_url}: {e}")

        # 2. Fallback: yt_dlp Python API
        try:
            import yt_dlp
            from bot.services.audio_extractor import _get_ffmpeg

            output_tpl = str(user_dir / "%(id)s.%(ext)s")
            ffmpeg_bin = _get_ffmpeg()
            ydl_opts = {
                "format": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720]/best",
                "merge_output_format": "mp4",
                "outtmpl": output_tpl,
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "max_filesize": 50 * 1024 * 1024,
            }
            if ffmpeg_bin and ffmpeg_bin != "ffmpeg":
                ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_bin).parent)

            await asyncio.to_thread(lambda: yt_dlp.YoutubeDL(ydl_opts).extract_info(youtube_url, download=True))
            for f in user_dir.iterdir():
                if f.suffix in (".mp4", ".mkv", ".webm") and f.is_file() and f.stat().st_size > 0:
                    return f
        except Exception as e:
            logger.warning(f"yt_dlp video fallback failed for {youtube_url}: {e}")

        return None

    @staticmethod
    def _format_duration(seconds: int) -> str:
        """Format seconds into M:SS format."""
        if seconds <= 0:
            return "0:00"
        m = seconds // 60
        s = seconds % 60
        return f"{m}:{s:02d}"


youtube_downloader = YouTubeAudioDownloader()
