"""Handler for video download — fast, minimal messages."""

import logging

from aiogram import F, Router
from aiogram.types import CallbackQuery

from bot.database.models import ProcessingStatus, RequestType
from bot.database.repositories import RequestRepository, UserRepository
from bot.handlers.instagram import get_pending_url
from bot.i18n import t
from bot.services.instagram_downloader import instagram_downloader
from bot.services.telegram_sender import TelegramSender
from bot.utils.file_manager import file_manager
from bot.config import config

logger = logging.getLogger(__name__)
router = Router(name="video")


@router.callback_query(F.data.startswith("action:video:"))
async def on_download_video(callback: CallbackQuery) -> None:
    """Handle video download — fast and simple."""
    if not callback.from_user or not callback.data or not callback.message:
        return

    telegram_id = callback.from_user.id
    url_hash = callback.data.split(":")[2]

    url = get_pending_url(telegram_id, url_hash)
    if not url:
        lang = await UserRepository.get_language(telegram_id) or "uz"
        await callback.answer(t("error_generic", lang), show_alert=True)
        return

    lang = await UserRepository.get_language(telegram_id) or "uz"
    await callback.answer()

    user = await UserRepository.get_or_create(telegram_id)
    request = await RequestRepository.create(
        user_id=user.id, instagram_url=url, request_type=RequestType.VIDEO,
    )

    # Single status message
    await callback.message.edit_text(t("downloading_video", lang))

    try:
        await RequestRepository.update_status(request.id, ProcessingStatus.PROCESSING)

        # Download video
        result = await instagram_downloader.download_video(url, telegram_id)

        if not result.success:
            if result.is_private:
                await callback.message.edit_text(t("video_private", lang))
            elif result.error == "file_too_large":
                await callback.message.edit_text(
                    t("video_too_large", lang, max_mb=config.file_limit.max_video_size_mb)
                )
            elif result.error == "link_unavailable":
                await callback.message.edit_text(t("link_unavailable", lang))
            else:
                await callback.message.edit_text(t("video_error", lang))
            await RequestRepository.update_status(
                request.id, ProcessingStatus.FAILED, error_message=result.error
            )
            return

        # Send media immediately — support video, single photo, or carousel album
        sender = TelegramSender(callback.bot)
        if result.media_type == "album" and result.media_files:
            sent = await sender.send_media_group(
                chat_id=telegram_id,
                media_paths=result.media_files,
            )
        elif result.media_type == "photo" and result.file_path:
            sent = await sender.send_photo(
                chat_id=telegram_id,
                photo_path=result.file_path,
            )
        else:
            sent = await sender.send_video(
                chat_id=telegram_id,
                video_path=result.file_path,
                thumbnail_path=result.thumbnail_path,
                width=result.width,
                height=result.height,
                duration=result.duration,
            )

        if sent:
            await callback.message.delete()
            await RequestRepository.update_status(request.id, ProcessingStatus.COMPLETED)
        else:
            await callback.message.edit_text(t("video_too_large", lang, max_mb=50))
            await RequestRepository.update_status(
                request.id, ProcessingStatus.FAILED, error_message="Send failed"
            )

    except Exception as e:
        logger.error(f"Video error for {telegram_id}: {e}", exc_info=True)
        try:
            await callback.message.edit_text(t("video_error", lang))
        except Exception:
            pass
        await RequestRepository.update_status(
            request.id, ProcessingStatus.FAILED, error_message=str(e)
        )
    finally:
        await file_manager.cleanup_user_files(telegram_id)
