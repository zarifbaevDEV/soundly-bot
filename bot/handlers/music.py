"""Handler for music — search, recognize, download audio, send."""

import asyncio
import html
import logging
import uuid
from typing import Dict, List

from aiogram import F, Router
from aiogram.types import CallbackQuery, Message

from bot.database.models import ProcessingStatus, RequestType
from bot.database.repositories import MusicHistoryRepository, RequestRepository, UserRepository
from bot.handlers.instagram import get_pending_url
from bot.i18n import t
from bot.keyboards.inline import get_track_list_keyboard, get_no_music_keyboard
from bot.services.audio_extractor import audio_extractor
from bot.services.instagram_downloader import instagram_downloader
from bot.services.music_recognition import music_recognition
from bot.services.music_search import music_search
from bot.services.youtube_downloader import YouTubeTrack, youtube_downloader
from bot.services.telegram_sender import TelegramSender
from bot.utils.file_manager import file_manager

logger = logging.getLogger(__name__)
router = Router(name="music")

_sessions: Dict[str, List[YouTubeTrack]] = {}


def _create_session(tracks: List[YouTubeTrack]) -> str:
    sid = uuid.uuid4().hex[:8]
    _sessions[sid] = tracks
    if len(_sessions) > 500:
        for k in list(_sessions.keys())[:100]:
            _sessions.pop(k, None)
    return sid


def _get_track(session_id: str, index: int) -> YouTubeTrack | None:
    tracks = _sessions.get(session_id)
    if tracks and 0 <= index < len(tracks):
        return tracks[index]
    return None


# ============================================================
# SONG NAME SEARCH
# ============================================================

async def do_song_search(message: Message, telegram_id: int, query: str, lang: str) -> None:
    """Search song by name, show results with numbered buttons."""
    status_msg = await message.answer(t("searching_versions", lang))

    try:
        result = await music_search.search_by_name(query, max_results=5)

        if not result.success or not result.tracks:
            await status_msg.edit_text(t("music_not_found", lang))
            return

        session_id = _create_session(result.tracks)
        tracks = result.tracks

        # Format clean header + numbered track list
        header_artist = tracks[0].artist
        if header_artist and header_artist != "Unknown":
            text = f"🎵 <b>{html.escape(header_artist)}</b> — {html.escape(tracks[0].title)}\n"
        else:
            text = f"🎵 <b>{html.escape(query)}</b>\n"
        for i, tr in enumerate(tracks, 1):
            text += f"\n<b>{i}. {html.escape(tr.title)}</b>  {tr.duration_formatted}"

        await status_msg.edit_text(
            text,
            reply_markup=get_track_list_keyboard(tracks, lang, session_id),
            parse_mode="HTML",
        )
    except Exception as e:
        logger.error(f"Search error '{query}': {e}", exc_info=True)
        try:
            await status_msg.edit_text(t("music_error", lang))
        except Exception:
            pass


# ============================================================
# INSTAGRAM MUSIC RECOGNITION
# ============================================================

@router.callback_query(F.data.startswith("action:music:"))
async def on_find_music(callback: CallbackQuery) -> None:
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

    user = await UserRepository.get_or_create(
        telegram_id,
        username=callback.from_user.username,
        full_name=callback.from_user.full_name,
    )
    request = await RequestRepository.create(
        user_id=user.id, instagram_url=url, request_type=RequestType.MUSIC,
    )

    await callback.message.edit_text(t("analyzing_music", lang))

    try:
        await RequestRepository.update_status(request.id, ProcessingStatus.PROCESSING)

        # Download video
        dl = await instagram_downloader.download_video(url, telegram_id)
        if not dl.success:
            if dl.is_private:
                err = "video_private"
            elif dl.error == "link_unavailable":
                err = "link_unavailable"
            else:
                err = "video_error"
            await callback.message.edit_text(t(err, lang))
            await RequestRepository.update_status(request.id, ProcessingStatus.FAILED, error_message=dl.error)
            return

        from bot.services.music_recognition import RecognitionResult
        recognition: RecognitionResult | None = None

        # If metadata from Instagram post already contains track/artist
        if dl.track or dl.artist:
            recognition = RecognitionResult(
                success=True,
                provider="Instagram",
                artist=dl.artist or "",
                title=dl.track or "",
            )

        # Otherwise extract audio from video and run audio fingerprinting
        if not recognition or not recognition.success:
            if not dl.file_path or not dl.file_path.exists():
                await callback.message.edit_text(t("video_error", lang))
                await RequestRepository.update_status(request.id, ProcessingStatus.FAILED, error_message="File not found")
                return

            await callback.message.edit_text(t("fingerprinting_music", lang))

            user_dir = file_manager.create_user_temp_dir(telegram_id)
            audio_path = await audio_extractor.extract_for_recognition(dl.file_path, user_dir, offset_ratio=0.25)
            if not audio_path:
                has_audio = await audio_extractor.has_audio_stream(dl.file_path)
                if not has_audio:
                    await callback.message.edit_text(t("no_audio_in_video", lang))
                else:
                    await callback.message.edit_text(t("music_error", lang))
                await RequestRepository.update_status(request.id, ProcessingStatus.FAILED, error_message="Audio extraction failed")
                return

            recognition = await music_recognition.recognize(audio_path)
            audio_path_2 = None
            if not recognition.success and (dl.duration or 0) >= 8:
                audio_path_2 = await audio_extractor.extract_for_recognition(dl.file_path, user_dir, offset_ratio=0.55)
                if audio_path_2:
                    rec2 = await music_recognition.recognize(audio_path_2)
                    if rec2.success:
                        recognition = rec2

            if not recognition.success and (dl.duration or 0) >= 20:
                audio_path_3 = await audio_extractor.extract_for_recognition(dl.file_path, user_dir, offset_ratio=0.78)
                if audio_path_3:
                    rec3 = await music_recognition.recognize(audio_path_3)
                    if rec3.success:
                        recognition = rec3

            # Try tempo-normalized audio for slowed/sped-up/phonk remixes
            if not recognition.success:
                for tempo in (1.18, 0.85, 1.08):
                    adj_path = await audio_extractor.adjust_tempo(audio_path, tempo)
                    if adj_path:
                        rec_tempo = await music_recognition.recognize(adj_path)
                        if rec_tempo.success:
                            recognition = rec_tempo
                            break
                if not recognition.success and audio_path_2:
                    adj_path_2 = await audio_extractor.adjust_tempo(audio_path_2, 1.18)
                    if adj_path_2:
                        rec_tempo_2 = await music_recognition.recognize(adj_path_2)
                        if rec_tempo_2.success:
                            recognition = rec_tempo_2

            # Fallback to Instagram's own track/artist metadata if fingerprinting missed
            if not recognition.success and (dl.track or dl.artist):
                recognition.success = True
                recognition.artist = dl.artist or ""
                recognition.title = dl.track or ""

        if not recognition or not recognition.success:
            await callback.message.edit_text(t("recognition_not_found", lang), reply_markup=get_no_music_keyboard(lang))
            await RequestRepository.update_status(request.id, ProcessingStatus.FAILED, error_message=getattr(recognition, "error", "Not recognized"))
            return

        await MusicHistoryRepository.create(
            user_id=user.id, artist=recognition.artist,
            track_name=recognition.title, album=recognition.album, instagram_url=url,
        )

        # Search YouTube for downloadable track
        sr = await music_search.search_by_recognition(recognition.artist, recognition.title)
        yt_url = sr.tracks[0].url if (sr.success and sr.tracks) else None

        from bot.handlers.recognition import format_recognition_card
        card_text = format_recognition_card(recognition, lang, youtube_url=yt_url)

        if sr.success and sr.tracks:
            session_id = _create_session(sr.tracks)
            card_text += "\n"
            for i, tr in enumerate(sr.tracks, 1):
                card_text += f"\n<b>{i}. {html.escape(tr.title)}</b>  {tr.duration_formatted}"

            await callback.message.edit_text(
                card_text,
                reply_markup=get_track_list_keyboard(sr.tracks, lang, session_id),
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        else:
            await callback.message.edit_text(
                card_text,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
        await RequestRepository.update_status(request.id, ProcessingStatus.COMPLETED)

    except Exception as e:
        logger.error(f"Music error {telegram_id}: {e}", exc_info=True)
        try:
            await callback.message.edit_text(t("music_error", lang))
        except Exception:
            pass
        await RequestRepository.update_status(request.id, ProcessingStatus.FAILED, error_message=str(e))
    finally:
        await file_manager.cleanup_user_files(telegram_id)


# ============================================================
# DOWNLOAD AUDIO — numbered button click
# ============================================================

@router.callback_query(F.data.startswith("dlaudio:"))
async def on_download_audio(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return

    telegram_id = callback.from_user.id
    parts = callback.data.split(":")
    if len(parts) != 3:
        return

    session_id, track_index = parts[1], int(parts[2])
    track = _get_track(session_id, track_index)
    if not track:
        await callback.answer("❌", show_alert=True)
        return

    lang = await UserRepository.get_language(telegram_id) or "uz"
    await callback.answer()

    # Short status
    status_msg = await callback.message.answer(f"⬇️ {html.escape(track.title)}...")

    result = None
    try:
        track_url = track.url or f"https://www.youtube.com/watch?v={track.id}"
        fb_query = f"{track.artist} {track.title}" if track.artist and track.artist != "Unknown" else track.title
        result = await youtube_downloader.download_audio(
            track_url, telegram_id, fallback_query=fb_query,
        )

        if not result.success:
            await status_msg.edit_text("❌")
            return

        sender = TelegramSender(callback.bot)
        sent = await sender.send_audio(
            chat_id=telegram_id,
            audio_path=result.file_path,
            title=result.title,
            performer=result.artist,
            duration=result.duration,
        )

        if sent:
            await status_msg.delete()
        else:
            await status_msg.edit_text("❌")

    except Exception as e:
        logger.error(f"Audio dl error: {e}", exc_info=True)
        try:
            await status_msg.edit_text("❌")
        except Exception:
            pass
    finally:
        if result and result.file_path:
            await file_manager._remove_directory(result.file_path.parent)


# ============================================================
# DOWNLOAD VIDEO — "Video" button
# ============================================================

@router.callback_query(F.data.startswith("dlvid:"))
async def on_download_video_music(callback: CallbackQuery) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return

    telegram_id = callback.from_user.id
    parts = callback.data.split(":")
    if len(parts) != 3:
        return

    session_id, track_index = parts[1], int(parts[2])
    track = _get_track(session_id, track_index)
    if not track:
        await callback.answer("❌", show_alert=True)
        return

    lang = await UserRepository.get_language(telegram_id) or "uz"
    await callback.answer()

    status_msg = await callback.message.answer(f"⬇️ {html.escape(track.title)}...")

    video_path = None
    try:
        yt_url = track.url or f"https://www.youtube.com/watch?v={track.id}"
        if "soundcloud.com" in yt_url:
            q = f"{track.artist} {track.title}" if track.artist and track.artist != "Unknown" else track.title
            yt_url = f"ytsearch1:{q}"
        video_path = await youtube_downloader.download_video(yt_url, telegram_id)

        if not video_path or not video_path.exists():
            await status_msg.edit_text("❌")
            return

        if video_path.stat().st_size > 50 * 1024 * 1024:
            await status_msg.edit_text(t("video_too_large", lang, max_mb=50))
            return

        sender = TelegramSender(callback.bot)
        sent = await sender.send_video(
            chat_id=telegram_id, video_path=video_path,
            duration=track.duration_seconds,
        )

        if sent:
            await status_msg.delete()
        else:
            await status_msg.edit_text("❌")

    except Exception as e:
        logger.error(f"Video dl error: {e}", exc_info=True)
        try:
            await status_msg.edit_text("❌")
        except Exception:
            pass
    finally:
        if video_path:
            await file_manager._remove_directory(video_path.parent)


@router.callback_query(F.data == "retry")
async def on_retry(callback: CallbackQuery) -> None:
    if not callback.from_user:
        return
    lang = await UserRepository.get_language(callback.from_user.id) or "uz"
    await callback.message.edit_text(t("send_instagram_link", lang))
    await callback.answer()
