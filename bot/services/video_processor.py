"""Video processing service using FFmpeg/FFprobe."""

import asyncio
import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class VideoInfo:
    """Video file metadata."""
    width: int = 0
    height: int = 0
    duration: float = 0.0
    codec: str = ""
    bitrate: int = 0
    fps: float = 0.0
    has_audio: bool = False
    audio_codec: str = ""
    filesize: int = 0


class VideoProcessor:
    """Processes video files using FFmpeg."""

    async def get_video_info(self, file_path: Path) -> Optional[VideoInfo]:
        """Get video metadata using ffprobe."""
        cmd = [
            "ffprobe",
            "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(file_path),
        ]

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=30)

            if process.returncode != 0:
                return None

            data = json.loads(stdout.decode("utf-8"))
            info = VideoInfo()

            # Parse video stream
            for stream in data.get("streams", []):
                if stream.get("codec_type") == "video":
                    info.width = int(stream.get("width", 0))
                    info.height = int(stream.get("height", 0))
                    info.codec = stream.get("codec_name", "")
                    info.fps = _parse_fps(stream.get("r_frame_rate", "0/1"))
                elif stream.get("codec_type") == "audio":
                    info.has_audio = True
                    info.audio_codec = stream.get("codec_name", "")

            # Parse format info
            fmt = data.get("format", {})
            info.duration = float(fmt.get("duration", 0))
            info.bitrate = int(fmt.get("bit_rate", 0))
            info.filesize = int(fmt.get("size", 0))

            return info

        except Exception as e:
            logger.error(f"Error getting video info: {e}")
            return None

    async def ensure_playable(self, input_path: Path, output_path: Path) -> bool:
        """
        Ensure video is in a Telegram-compatible format.

        Only re-encodes if necessary. Preserves original quality.
        """
        info = await self.get_video_info(input_path)
        if info is None:
            return False

        # Check if the video is already compatible with Telegram
        # Telegram supports H.264 video + AAC audio in MP4 container
        needs_reencode = False
        video_codec_args = ["-c:v", "copy"]
        audio_codec_args = ["-c:a", "copy"]

        if info.codec not in ("h264", "avc1"):
            needs_reencode = True
            video_codec_args = [
                "-c:v", "libx264",
                "-preset", "fast",
                "-crf", "18",  # High quality
            ]

        if info.has_audio and info.audio_codec not in ("aac", "mp4a"):
            audio_codec_args = ["-c:a", "aac", "-b:a", "192k"]

        if not needs_reencode and input_path.suffix == ".mp4":
            # Already compatible, no processing needed
            return True

        cmd = [
            "ffmpeg",
            "-y",
            "-i", str(input_path),
            *video_codec_args,
            *audio_codec_args,
            "-movflags", "+faststart",
            str(output_path),
        ]

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=300)

            if process.returncode != 0:
                logger.error(f"FFmpeg error: {stderr.decode('utf-8', errors='replace')[:500]}")
                return False

            return output_path.exists()

        except asyncio.TimeoutError:
            logger.error("Video processing timed out.")
            return False
        except Exception as e:
            logger.error(f"Video processing error: {e}")
            return False

    async def generate_thumbnail(
        self, video_path: Path, output_path: Path, time_offset: float = 1.0
    ) -> bool:
        """Generate a thumbnail from a video."""
        cmd = [
            "ffmpeg",
            "-y",
            "-i", str(video_path),
            "-ss", str(time_offset),
            "-vframes", "1",
            "-q:v", "2",
            str(output_path),
        ]

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await asyncio.wait_for(process.communicate(), timeout=30)
            return process.returncode == 0 and output_path.exists()
        except Exception as e:
            logger.error(f"Thumbnail generation error: {e}")
            return False


def _parse_fps(fps_str: str) -> float:
    """Parse FPS from ffprobe r_frame_rate format (e.g., '30/1')."""
    try:
        parts = fps_str.split("/")
        if len(parts) == 2:
            num, den = int(parts[0]), int(parts[1])
            return num / den if den != 0 else 0.0
        return float(fps_str)
    except (ValueError, ZeroDivisionError):
        return 0.0


video_processor = VideoProcessor()
