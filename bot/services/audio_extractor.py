"""Audio extraction service from video files using FFmpeg."""

import asyncio
import logging
import os
import shutil
from pathlib import Path
from typing import Optional, Tuple

logger = logging.getLogger(__name__)


def _get_ffmpeg() -> str:
    """Find ffmpeg binary, activating static_ffmpeg if needed."""
    path = shutil.which("ffmpeg")
    if not path:
        try:
            import static_ffmpeg
            static_ffmpeg.add_paths()
            path = shutil.which("ffmpeg")
        except Exception:
            pass
    return path or "ffmpeg"


def _get_ffprobe() -> str:
    """Find ffprobe binary, activating static_ffmpeg if needed."""
    path = shutil.which("ffprobe")
    if not path:
        try:
            import static_ffmpeg
            static_ffmpeg.add_paths()
            path = shutil.which("ffprobe")
        except Exception:
            pass
    return path or "ffprobe"


class AudioExtractor:
    """Extracts audio from video/audio files for music recognition."""

    async def has_audio_stream(self, file_path: Path) -> bool:
        """Check whether the media file contains at least one audio stream."""
        cmd = [
            _get_ffprobe(),
            "-v", "quiet",
            "-select_streams", "a:0",
            "-show_entries", "stream=codec_type",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(file_path),
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, env=os.environ.copy(), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=15)
            return proc.returncode == 0 and "audio" in stdout.decode().lower()
        except Exception as e:
            logger.warning(f"ffprobe audio stream check failed: {e}")
            return True  # Assume audio exists if ffprobe couldn't determine

    async def prepare_for_recognition(
        self,
        input_path: Path,
        output_dir: Path,
        offset_ratio: float = 0.25,
    ) -> Tuple[Optional[Path], Optional[str]]:
        """
        Validate and convert any audio/video file into a 16-bit PCM WAV segment for fingerprinting.

        Returns:
            (wav_path, error_code) where error_code is None, 'no_audio', 'too_short', or 'failed'.
        """
        if not await self.has_audio_stream(input_path):
            return None, "no_audio"

        duration = await self._get_duration(input_path)
        if 0 < duration < 2.0:
            return None, "too_short"

        segment_duration = min(18, max(3, int(duration))) if duration > 0 else 15
        if duration > 15:
            start_time = max(0.0, min(duration * offset_ratio, duration - segment_duration))
        else:
            start_time = 0.0

        tag = int(offset_ratio * 100)
        output_path = output_dir / f"{input_path.stem}_rec_{tag}.wav"

        success = await self.extract_audio(
            video_path=input_path,
            output_path=output_path,
            duration=segment_duration,
            start_time=start_time,
        )
        if not success:
            return None, "failed"
        return output_path, None

    async def extract_audio(
        self,
        video_path: Path,
        output_path: Path,
        duration: Optional[int] = None,
        start_time: float = 0.0,
    ) -> bool:
        """Extract audio from a video file using FFmpeg with fast seeking."""
        cmd = [_get_ffmpeg(), "-y"]

        if start_time > 0:
            cmd.extend(["-ss", str(start_time)])
        if duration:
            cmd.extend(["-t", str(duration)])

        cmd.extend([
            "-i", str(video_path),
            "-vn",              # No video
            "-ac", "1",         # Mono
            "-ar", "44100",     # 44.1 kHz sample rate
            "-acodec", "pcm_s16le",  # 16-bit PCM WAV
            str(output_path),
        ])

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                env=os.environ.copy(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=30)

            if process.returncode != 0:
                error_msg = stderr.decode("utf-8", errors="replace")[:300]
                logger.error(f"Audio extraction failed: {error_msg}")
                return False

            if not output_path.exists() or output_path.stat().st_size == 0:
                logger.error("Audio extraction produced empty file.")
                return False

            logger.info(f"Audio extracted: {output_path} ({output_path.stat().st_size} bytes)")
            return True

        except asyncio.TimeoutError:
            logger.error("Audio extraction timed out.")
            return False
        except Exception as e:
            logger.error(f"Audio extraction error: {e}")
            return False

    async def extract_for_recognition(
        self,
        video_path: Path,
        output_dir: Path,
        offset_ratio: float = 0.25,
    ) -> Optional[Path]:
        """Extract an audio segment optimized for ultra-fast music recognition."""
        tag = int(offset_ratio * 100)
        output_path = output_dir / f"{video_path.stem}_audio_{tag}.wav"

        duration = await self._get_duration(video_path)
        if duration <= 0:
            duration = 15.0

        segment_duration = min(12, max(3, int(duration)))

        if duration <= segment_duration + 1.0:
            start_time = 0.0
        else:
            max_start = max(0.0, duration - segment_duration)
            start_time = min(max_start, duration * offset_ratio)

        success = await self.extract_audio(
            video_path=video_path,
            output_path=output_path,
            duration=segment_duration,
            start_time=start_time,
        )

        if not success and start_time > 0.0:
            # Fallback: start from beginning
            success = await self.extract_audio(
                video_path=video_path,
                output_path=output_path,
                duration=segment_duration,
                start_time=0.0,
            )

        return output_path if success else None

    async def adjust_tempo(
        self,
        audio_path: Path,
        tempo: float,
    ) -> Optional[Path]:
        """Create a tempo-adjusted copy of WAV audio for recognizing slowed/sped-up tracks."""
        output_path = audio_path.with_name(f"{audio_path.stem}_t{int(tempo * 100)}.wav")
        cmd = [
            _get_ffmpeg(), "-y", "-i", str(audio_path),
            "-af", f"atempo={tempo}",
            "-ac", "1", "-ar", "44100", "-acodec", "pcm_s16le",
            str(output_path),
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, env=os.environ.copy(), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(proc.communicate(), timeout=20)
            if proc.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0:
                return output_path
        except Exception as e:
            logger.debug(f"Tempo adjust ({tempo}) failed: {e}")
        return None

    async def _get_duration(self, file_path: Path) -> float:
        """Get media file duration in seconds."""
        cmd = [
            _get_ffprobe(),
            "-v", "quiet",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(file_path),
        ]

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                env=os.environ.copy(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=15)

            if process.returncode == 0:
                return float(stdout.decode().strip())
        except Exception as e:
            logger.warning(f"Could not get duration: {e}")

        return 30.0  # Default assumption


audio_extractor = AudioExtractor()
