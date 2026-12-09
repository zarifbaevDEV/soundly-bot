"""YouTube audio downloader — downloads audio from YouTube using yt-dlp."""

import asyncio
import json
import logging
import uuid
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
        """Fast parallel SoundCloud + YouTube search for maximum download reliability on datacenter IPs."""
        fetch_count = max_results + 3
        sc_task = self._search_source(f"scsearch{fetch_count}:{query}", max_results)
        yt_task = self._search_source(f"ytsearch{fetch_count}:{query}", max_results)
        sc_tracks, yt_tracks = await asyncio.gather(sc_task, yt_task)

        # Prefer SoundCloud tracks first (never blocked by YouTube bot-check on Railway), then YouTube
        combined: List[YouTubeTrack] = []
        seen_urls: set[str] = set()
        for tr in (sc_tracks[:3] + yt_tracks + sc_tracks[3:]):
            if tr.url not in seen_urls:
                seen_urls.add(tr.url)
                combined.append(tr)
                if len(combined) >= max_results:
                    break

        if not combined and "audio" not in query.lower():
            logger.info(f"Trying broader search for '{query} audio'...")
            combined = await self._search_source(f"ytsearch{fetch_count}:{query} audio", max_results)

        logger.info(f"Music search '{query}': found {len(combined)} tracks (SC={len(sc_tracks)}, YT={len(yt_tracks)})")
        return combined

    async def _search_source(self, search_expr: str, max_results: int) -> List[YouTubeTrack]:
        """Run fast in-process yt-dlp flat-playlist search."""
        import yt_dlp

        def _extract():
            ydl_opts = {
                "quiet": True,
                "no_warnings": True,
                "extract_flat": "in_playlist",
                "skip_download": True,
                "ignoreerrors": True,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                return ydl.extract_info(search_expr, download=False)

        try:
            info = await asyncio.wait_for(asyncio.to_thread(_extract), timeout=15)
            if not info:
                return []

            entries = info.get("entries") or []
            tracks = []
            long_tracks = []
            seen_ids = set()

            for data in entries:
                if not data or not isinstance(data, dict):
                    continue
                if data.get("_type") == "playlist" or data.get("ie_key") == "YoutubeTab":
                    continue
                if data.get("is_live") or data.get("live_status") in ("is_live", "is_upcoming"):
                    continue

                track_id = str(data.get("id") or "")
                if not track_id or track_id in seen_ids:
                    continue
                seen_ids.add(track_id)

                raw_duration = data.get("duration")
                duration = int(raw_duration) if raw_duration is not None else 0

                # Skip very short clips (< 15s Shorts) or 0-duration streams
                if duration <= 0 or duration < 15:
                    continue

                track_url = data.get("webpage_url") or data.get("url") or f"https://www.youtube.com/watch?v={track_id}"
                if "api.soundcloud.com" in track_url or "api-v2.soundcloud.com" in track_url:
                    continue
                track = YouTubeTrack(
                    id=track_id,
                    title=data.get("title") or "Unknown",
                    artist=data.get("uploader") or data.get("channel") or "Unknown",
                    duration_seconds=duration,
                    duration_formatted=self._format_duration(duration) if duration > 0 else "?:??",
                    url=track_url,
                    thumbnail_url=data.get("thumbnail", ""),
                )
                if duration > 1200:
                    long_tracks.append(track)
                else:
                    tracks.append(track)
                    if len(tracks) >= max_results:
                        break

            if len(tracks) < max_results and long_tracks:
                tracks.extend(long_tracks[: max_results - len(tracks)])

            return tracks

        except asyncio.TimeoutError:
            logger.warning(f"Search timed out: {search_expr}")
            return []
        except Exception as e:
            logger.error(f"Search error ({search_expr}): {e}")
            return []

    @staticmethod
    def _clean_query(query: str) -> str:
        """Normalize fancy Unicode and strip bracketed YouTube tags for cleaner fallback searches."""
        import re
        import unicodedata

        q = unicodedata.normalize("NFKC", query or "")
        q = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", q)
        q = re.sub(r"\s+", " ", q).strip()
        return q or (query or "").strip()

    async def download_audio(
        self,
        youtube_url: str,
        user_id: int,
        fallback_query: Optional[str] = None,
    ) -> AudioDownloadResult:
        """
        Download audio from a YouTube (or SoundCloud) URL as M4A/MP3.

        Uses an isolated per-task temp directory so concurrent clicks never delete each other's files.
        """
        user_dir = file_manager.create_user_temp_dir(user_id)
        task_dir = user_dir / uuid.uuid4().hex[:8]
        task_dir.mkdir(parents=True, exist_ok=True)

        # 1. Try yt_dlp Python API first (fast 0.5-2s, avoids pytubefix hang)
        res = await self._download_with_ytdlp_api(youtube_url, task_dir)
        if res.success:
            return res

        # 2. If it's a YouTube URL, try pytubefix fallback
        if "youtube.com" in youtube_url or "youtu.be" in youtube_url:
            res = await self._download_with_pytubefix(youtube_url, task_dir)
            if res.success:
                return res

        # 3. Fallback: SoundCloud & alternative YouTube upload using cleaned query
        if fallback_query:
            clean_q = self._clean_query(fallback_query)
            if not youtube_url.startswith("scsearch"):
                logger.info(f"Primary audio failed, trying SoundCloud fallback for '{clean_q}'")
                sc_res = await self._download_with_ytdlp_api(f"scsearch1:{clean_q}", task_dir)
                if sc_res.success:
                    return sc_res

                # Try shorter query (e.g., song title only without long artist list)
                short_q = " ".join(clean_q.split()[:4])
                if short_q and short_q != clean_q:
                    sc_short = await self._download_with_ytdlp_api(f"scsearch1:{short_q}", task_dir)
                    if sc_short.success:
                        return sc_short

            logger.info(f"SoundCloud failed, trying alternative YouTube upload for '{clean_q} audio'")
            yt_alt = await self._download_with_ytdlp_api(f"ytsearch1:{clean_q} audio", task_dir)
            if yt_alt.success:
                return yt_alt

        await file_manager._remove_directory(task_dir)
        return res

    async def _download_with_pytubefix(self, youtube_url: str, user_dir: Path) -> AudioDownloadResult:
        """Download audio stream via pytubefix (preferring native m4a/mp4, converting webm to mp3)."""
        result = AudioDownloadResult()
        try:
            from pytubefix import YouTube
        except ImportError:
            result.error = "pytubefix not installed"
            return result

        def _fetch():
            last_err = None
            for client in ("ANDROID", "IOS"):
                try:
                    yt = YouTube(youtube_url, client=client)
                    stream = (
                        yt.streams.filter(only_audio=True, file_extension="mp4")
                        .order_by("abr")
                        .desc()
                        .first()
                    ) or yt.streams.get_audio_only()
                    if not stream:
                        continue
                    out_file = stream.download(output_path=str(user_dir), filename_prefix="ptf_")
                    return Path(out_file), yt.title or "Unknown", yt.author or "Unknown", int(yt.length or 0)
                except Exception as exc:
                    last_err = exc
                    continue
            raise last_err or RuntimeError("No audio stream found")

        try:
            raw_path, title, author, duration = await asyncio.wait_for(
                asyncio.to_thread(_fetch), timeout=4
            )
            if not raw_path.exists() or raw_path.stat().st_size == 0:
                result.error = "pytubefix produced empty file"
                return result

            # Ensure Telegram send_audio compatible format (.mp3 or .m4a)
            final_path = raw_path
            if raw_path.suffix.lower() == ".mp4":
                m4a_path = raw_path.with_suffix(".m4a")
                raw_path.rename(m4a_path)
                final_path = m4a_path
            elif raw_path.suffix.lower() not in (".mp3", ".m4a"):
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
            "format": "bestaudio[ext=m4a]/bestaudio[ext=mp3]/bestaudio/best",
            "outtmpl": output_template,
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "extractor_args": {"youtube": {"player_client": ["android", "ios", "tv"]}},
        }
        if ffmpeg_bin and ffmpeg_bin != "ffmpeg":
            ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_bin).parent)

        def _do():
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                return ydl.extract_info(url_or_search, download=True)

        try:
            info = await asyncio.wait_for(asyncio.to_thread(_do), timeout=14)
            if not info:
                result.error = "No info extracted."
                return result
            if "entries" in info and info["entries"]:
                info = info["entries"][0]

            video_id = info.get("id", "audio")
            downloaded_path = None
            for f in user_dir.iterdir():
                if f.is_file() and f.name.startswith(f"yt_{video_id}") and f.stat().st_size > 1024:
                    downloaded_path = f
                    break
            if not downloaded_path:
                for f in user_dir.iterdir():
                    if f.suffix.lower() in (".mp3", ".m4a", ".mp4", ".webm", ".opus", ".ogg") and f.is_file() and f.stat().st_size > 1024:
                        downloaded_path = f
                        break

            if not downloaded_path or not downloaded_path.exists():
                result.error = "Downloaded audio file not found."
                return result

            # Native .m4a/.mp3 sent directly (zero re-encoding delay); only convert .webm/.opus/.ogg
            final_path = downloaded_path
            if downloaded_path.suffix.lower() == ".mp4":
                m4a_path = downloaded_path.with_suffix(".m4a")
                downloaded_path.rename(m4a_path)
                final_path = m4a_path
            elif downloaded_path.suffix.lower() not in (".mp3", ".m4a"):
                mp3_path = downloaded_path.with_suffix(".mp3")
                if await self._convert_to_mp3(downloaded_path, mp3_path):
                    await file_manager.cleanup_file(downloaded_path)
                    final_path = mp3_path

            file_size = final_path.stat().st_size
            if file_size > 50 * 1024 * 1024:
                result.error = "Audio file too large for Telegram."
                await file_manager.cleanup_file(final_path)
                return result

            result.success = True
            result.file_path = final_path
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
        """Download YouTube video (<= 720p, <= 50MB) in an isolated task directory."""
        user_dir = file_manager.create_user_temp_dir(user_id)
        task_dir = user_dir / uuid.uuid4().hex[:8]
        task_dir.mkdir(parents=True, exist_ok=True)

        # 1. Try yt_dlp Python API first (works for both URLs and ytsearch1:... queries)
        try:
            import yt_dlp
            from bot.services.audio_extractor import _get_ffmpeg

            output_tpl = str(task_dir / "%(id)s.%(ext)s")
            ffmpeg_bin = _get_ffmpeg()
            ydl_opts = {
                "format": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720]/best",
                "merge_output_format": "mp4",
                "outtmpl": output_tpl,
                "quiet": True,
                "no_warnings": True,
                "noplaylist": True,
                "max_filesize": 50 * 1024 * 1024,
                "extractor_args": {"youtube": {"player_client": ["android", "ios", "tv"]}},
            }
            if ffmpeg_bin and ffmpeg_bin != "ffmpeg":
                ydl_opts["ffmpeg_location"] = str(Path(ffmpeg_bin).parent)

            await asyncio.wait_for(
                asyncio.to_thread(lambda: yt_dlp.YoutubeDL(ydl_opts).extract_info(youtube_url, download=True)),
                timeout=35,
            )
            for f in task_dir.iterdir():
                if f.suffix.lower() in (".mp4", ".mkv", ".webm") and f.is_file() and f.stat().st_size > 0:
                    return f
        except Exception as e:
            logger.warning(f"yt_dlp video failed for {youtube_url}: {e}")

        # 2. Fallback: pytubefix progressive MP4 (only for direct YouTube URLs)
        if not youtube_url.startswith("ytsearch"):
            try:
                from pytubefix import YouTube

                def _fetch_ptf():
                    for client in ("ANDROID", "IOS"):
                        try:
                            yt = YouTube(youtube_url, client=client)
                            stream = (
                                yt.streams.filter(progressive=True, file_extension="mp4")
                                .order_by("resolution")
                                .desc()
                                .first()
                            )
                            if stream and (not stream.filesize or stream.filesize <= 50 * 1024 * 1024):
                                return Path(stream.download(output_path=str(task_dir), filename_prefix="vid_"))
                        except Exception:
                            continue
                    return None

                ptf_path = await asyncio.wait_for(asyncio.to_thread(_fetch_ptf), timeout=12)
                if ptf_path and ptf_path.exists() and ptf_path.stat().st_size > 0:
                    return ptf_path
            except Exception as e:
                logger.warning(f"pytubefix video fallback failed for {youtube_url}: {e}")

        await file_manager._remove_directory(task_dir)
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
