"""Telegram sender service — handles sending videos/audio/messages to users."""

import logging
from pathlib import Path
from typing import Optional

from aiogram import Bot
from aiogram.types import BufferedInputFile, FSInputFile

from bot.config import config

logger = logging.getLogger(__name__)


class TelegramSender:
    """Handles sending files and messages via Telegram Bot API."""

    def __init__(self, bot: Bot):
        self.bot = bot

    async def send_video(
        self,
        chat_id: int,
        video_path: Path,
        caption: Optional[str] = None,
        thumbnail_path: Optional[Path] = None,
        width: Optional[int] = None,
        height: Optional[int] = None,
        duration: Optional[int] = None,
    ) -> bool:
        """
        Send a video file to a Telegram chat.

        Returns True if successful.
        """
        try:
            # Check file size (Telegram limit: 50 MB for bots)
            file_size = video_path.stat().st_size
            if file_size > 50 * 1024 * 1024:
                logger.warning(f"Video too large for Telegram: {file_size} bytes")
                return False

            video_file = FSInputFile(str(video_path))
            thumb_file = FSInputFile(str(thumbnail_path)) if thumbnail_path and thumbnail_path.exists() else None

            await self.bot.send_video(
                chat_id=chat_id,
                video=video_file,
                caption=caption,
                thumbnail=thumb_file,
                width=width,
                height=height,
                duration=duration,
                supports_streaming=True,
            )

            logger.info(f"Video sent to chat {chat_id}: {video_path.name}")
            return True

        except Exception as e:
            logger.error(f"Failed to send video to {chat_id}: {e}")
            return False

    async def send_photo(
        self,
        chat_id: int,
        photo_path: Path,
        caption: Optional[str] = None,
    ) -> bool:
        """Send a single photo to a Telegram chat."""
        try:
            photo_file = FSInputFile(str(photo_path))
            await self.bot.send_photo(
                chat_id=chat_id,
                photo=photo_file,
                caption=caption,
            )
            logger.info(f"Photo sent to chat {chat_id}: {photo_path.name}")
            return True
        except Exception as e:
            logger.error(f"Failed to send photo to {chat_id}: {e}")
            return False

    async def send_media_group(
        self,
        chat_id: int,
        media_paths: list[Path],
        caption: Optional[str] = None,
    ) -> bool:
        """Send an album of photos/videos to a Telegram chat."""
        try:
            from aiogram.types import InputMediaPhoto, InputMediaVideo

            for chunk in [media_paths[i:i + 10] for i in range(0, len(media_paths), 10)]:
                media = []
                for idx, path in enumerate(chunk):
                    f = FSInputFile(str(path))
                    cap = caption if idx == 0 else None
                    if path.suffix.lower() in (".mp4", ".mov", ".mkv", ".webm"):
                        media.append(InputMediaVideo(media=f, caption=cap))
                    else:
                        media.append(InputMediaPhoto(media=f, caption=cap))
                await self.bot.send_media_group(chat_id=chat_id, media=media)
            logger.info(f"Media group ({len(media_paths)} items) sent to chat {chat_id}")
            return True
        except Exception as e:
            logger.error(f"Failed to send media group to {chat_id}: {e}")
            return False

    async def send_audio(
        self,
        chat_id: int,
        audio_path: Path,
        title: Optional[str] = None,
        performer: Optional[str] = None,
        caption: Optional[str] = None,
        duration: Optional[int] = None,
    ) -> bool:
        """Send an audio file to a Telegram chat."""
        try:
            file_size = audio_path.stat().st_size
            if file_size > 50 * 1024 * 1024:
                logger.warning(f"Audio too large for Telegram: {file_size} bytes")
                return False

            audio_file = FSInputFile(str(audio_path))

            await self.bot.send_audio(
                chat_id=chat_id,
                audio=audio_file,
                title=title,
                performer=performer,
                caption=caption,
                duration=duration,
            )

            logger.info(f"Audio sent to chat {chat_id}: {audio_path.name}")
            return True

        except Exception as e:
            logger.error(f"Failed to send audio to {chat_id}: {e}")
            return False

    async def send_message(
        self,
        chat_id: int,
        text: str,
        reply_markup=None,
        parse_mode: Optional[str] = None,
    ) -> Optional[int]:
        """Send a text message. Returns message_id or None."""
        try:
            msg = await self.bot.send_message(
                chat_id=chat_id,
                text=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
            )
            return msg.message_id
        except Exception as e:
            logger.error(f"Failed to send message to {chat_id}: {e}")
            return None

    async def edit_message(
        self,
        chat_id: int,
        message_id: int,
        text: str,
        reply_markup=None,
        parse_mode: Optional[str] = None,
    ) -> bool:
        """Edit an existing message."""
        try:
            await self.bot.edit_message_text(
                chat_id=chat_id,
                message_id=message_id,
                text=text,
                reply_markup=reply_markup,
                parse_mode=parse_mode,
            )
            return True
        except Exception as e:
            logger.error(f"Failed to edit message {message_id} in {chat_id}: {e}")
            return False

    async def delete_message(self, chat_id: int, message_id: int) -> bool:
        """Delete a message."""
        try:
            await self.bot.delete_message(chat_id=chat_id, message_id=message_id)
            return True
        except Exception as e:
            logger.debug(f"Failed to delete message {message_id}: {e}")
            return False
