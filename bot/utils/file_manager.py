"""File manager utility for temporary file handling."""

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Optional

from bot.config import config

logger = logging.getLogger(__name__)


class FileManager:
    """Manages temporary files and cleanup."""

    def __init__(self, temp_dir: Optional[Path] = None):
        self.temp_dir = temp_dir or config.temp_dir
        self.temp_dir.mkdir(parents=True, exist_ok=True)

    def get_temp_path(self, filename: str) -> Path:
        """Get a full path for a temporary file."""
        return self.temp_dir / filename

    def create_user_temp_dir(self, user_id: int) -> Path:
        """Create a user-specific temporary directory."""
        user_dir = self.temp_dir / str(user_id)
        user_dir.mkdir(parents=True, exist_ok=True)
        return user_dir

    async def cleanup_file(self, filepath: Path) -> None:
        """Delete a single temporary file."""
        try:
            if filepath.exists():
                filepath.unlink()
                logger.debug(f"Cleaned up file: {filepath}")
        except OSError as e:
            logger.warning(f"Failed to delete file {filepath}: {e}")

    async def cleanup_user_files(self, user_id: int) -> None:
        """Delete all temporary files for a user."""
        user_dir = self.temp_dir / str(user_id)
        if user_dir.exists():
            await self._remove_directory(user_dir)
            logger.debug(f"Cleaned up user directory: {user_dir}")

    async def cleanup_old_files(self, max_age_seconds: int = 3600) -> None:
        """Remove all temporary files older than max_age_seconds."""
        now = time.time()
        cleaned = 0

        try:
            for item in self.temp_dir.rglob("*"):
                if item.is_file() and item.name != ".gitkeep":
                    file_age = now - item.stat().st_mtime
                    if file_age > max_age_seconds:
                        try:
                            item.unlink()
                            cleaned += 1
                        except OSError:
                            pass

            # Remove empty user directories
            for item in self.temp_dir.iterdir():
                if item.is_dir() and not any(item.iterdir()):
                    try:
                        item.rmdir()
                    except OSError:
                        pass

            if cleaned > 0:
                logger.info(f"Cleaned up {cleaned} old temporary files.")
        except Exception as e:
            logger.error(f"Error during cleanup: {e}")

    async def _remove_directory(self, path: Path) -> None:
        """Recursively remove a directory."""
        try:
            for item in path.rglob("*"):
                if item.is_file():
                    item.unlink()
            for item in sorted(path.rglob("*"), reverse=True):
                if item.is_dir():
                    item.rmdir()
            path.rmdir()
        except OSError as e:
            logger.warning(f"Error removing directory {path}: {e}")

    def get_file_size(self, filepath: Path) -> int:
        """Get file size in bytes."""
        try:
            return filepath.stat().st_size
        except OSError:
            return 0

    def file_size_ok(self, filepath: Path, max_bytes: Optional[int] = None) -> bool:
        """Check if file is within size limit."""
        max_size = max_bytes or config.file_limit.max_video_size_bytes
        return self.get_file_size(filepath) <= max_size


file_manager = FileManager()


async def periodic_cleanup(interval: int = 3600) -> None:
    """Background task that periodically cleans up temp files."""
    logger.info(f"Starting periodic cleanup every {interval} seconds.")
    while True:
        await asyncio.sleep(interval)
        await file_manager.cleanup_old_files(max_age_seconds=interval)
