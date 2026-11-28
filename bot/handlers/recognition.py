"""Handler for professional audio-fingerprinting music recognition (files & public links)."""

import html
import logging
import uuid
from pathlib import Path
from typing import Optional

from aiogram import F, Router
from aiogram.types import Message

from bot.database.repositories import MusicHistoryRepository, UserRepository
from bot.handlers.music import _create_session
from bot.i18n import t
from bot.keyboards.inline import get_track_list_keyboard
from bot.services.audio_extractor import audio_extractor
from bot.services.media_downloader import classify_url, extract_first_url, media_downloader
from bot.services.music_recognition import RecognitionResult, music_recognition
from bot.services.music_search import music_search
from bot.utils.file_manager import file_manager

logger = logging.getLogger(__name__)
router = Router(name="recognition")

SUPPORTED_AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".oga", ".opus", ".aac", ".flac"}
SUPPORTED_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi"}


def format_recognition_card(
    rec: RecognitionResult,
    lang: str,
    youtube_url: Optional[str] = None,
) -> str:
    """Format the music recognition result card with real API fields according to TZ."""
    if lang == "ru":
        header = "🎵 <b>МУЗЫКА НАЙДЕНА</b>"
        lbl_artist = "🎤 Исполнитель"
        lbl_title = "🎶 Песня"
        lbl_album = "💿 Альбом"
        lbl_date = "📅 Дата выхода"
        lbl_listen = "🔗 Слушать"
    else:
        header = "🎵 <b>MUSIQA TOPILDI</b>"
        lbl_artist = "🎤 Ijrochi"
        lbl_title = "🎶 Qo‘shiq"
        lbl_album = "💿 Albom"
        lbl_date = "📅 Chiqarilgan sana"
        lbl_listen = "🔗 Tinglash"

    lines = [
        header,
        "",
        f"{lbl_artist}: <b>{html.escape(rec.artist or 'Unknown')}</b>",
        f"{lbl_title}: <b>{html.escape(rec.title or 'Unknown')}</b>",
    ]
    if rec.album:
        lines.append(f"{lbl_album}: {html.escape(rec.album)}")
    if rec.release_date:
        lines.append(f"{lbl_date}: {html.escape(rec.release_date)}")

    links = []
    if rec.spotify_url:
        links.append(f'<a href="{html.escape(rec.spotify_url)}">Spotify</a>')
    yt = rec.youtube_url or youtube_url
    if yt:
        links.append(f'<a href="{html.escape(yt)}">YouTube</a>')
    if rec.apple_music_url:
        links.append(f'<a href="{html.escape(rec.apple_music_url)}">Apple Music</a>')
    if rec.song_link and rec.song_link not in (rec.spotify_url, rec.apple_music_url, yt):
        links.append(f'<a href="{html.escape(rec.song_link)}">SongLink</a>')

    if links:
        lines.append("")
        lines.append(f"{lbl_listen}:\n• " + "\n• ".join(links))

    return "\n".join(lines)


async def _run_fingerprinting_pipeline(
    input_path: Path,
    work_dir: Path,
    status_msg: Message,
    telegram_id: int,
    lang: str,
    source_url: Optional[str] = None,
) -> None:
    """Extract audio, run real fingerprinting (AudD/Shazam/ACRCloud), and send results."""
    await status_msg.edit_text(t("fingerprinting_music", lang))

    wav_path, prep_err = await audio_extractor.prepare_for_recognition(
        input_path, work_dir, offset_ratio=0.25
    )
    if prep_err == "no_audio":
        await status_msg.edit_text(t("no_audio_in_video", lang))
        return
    if prep_err == "too_short":
        await status_msg.edit_text(t("audio_too_short", lang))
        return
    if not wav_path:
        await status_msg.edit_text(t("music_error", lang))
        return

    rec = await music_recognition.recognize(wav_path)

    # Try second segment (55%) if first segment missed
    if not rec.success and not rec.api_error:
        wav_path_2, _ = await audio_extractor.prepare_for_recognition(
            input_path, work_dir, offset_ratio=0.55
        )
        if wav_path_2:
            rec = await music_recognition.recognize(wav_path_2)

    # Try tempo normalization for slowed/sped-up tracks
    if not rec.success and not rec.api_error:
        for tempo in (1.18, 0.85):
            adj = await audio_extractor.adjust_tempo(wav_path, tempo)
            if adj:
                rec = await music_recognition.recognize(adj)
                if rec.success:
                    break

    if not rec.success:
        if rec.api_error == "limit_reached":
            await status_msg.edit_text(t("api_limit_reached", lang))
        elif rec.api_error == "network_error":
            await status_msg.edit_text(t("network_error", lang))
        elif rec.api_error in ("unavailable", "invalid_token"):
            await status_msg.edit_text(t("api_unavailable", lang))
        else:
            await status_msg.edit_text(t("recognition_not_found", lang))
        return

    user = await UserRepository.get_or_create(telegram_id)
    await MusicHistoryRepository.create(
        user_id=user.id,
        artist=rec.artist,
        track_name=rec.title,
        album=rec.album,
        instagram_url=source_url,
    )

    # Also find downloadable tracks on YouTube so user can download MP3
    sr = await music_search.search_by_recognition(rec.artist, rec.title)
    yt_url = sr.tracks[0].url if (sr.success and sr.tracks) else None
    card_text = format_recognition_card(rec, lang, youtube_url=yt_url)

    if sr.success and sr.tracks:
        session_id = _create_session(sr.tracks)
        card_text += "\n"
        for i, tr in enumerate(sr.tracks, 1):
            card_text += f"\n<b>{i}. {html.escape(tr.title)}</b>  {tr.duration_formatted}"
        await status_msg.edit_text(
            card_text,
            reply_markup=get_track_list_keyboard(sr.tracks, lang, session_id),
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
    else:
        await status_msg.edit_text(
            card_text,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )


@router.message(F.voice | F.audio | F.video | F.video_note | F.document)
async def handle_telegram_media(message: Message) -> None:
    """Recognize music from Telegram Voice, Audio, Video, Video Note, or Document."""
    if not message.from_user:
        return

    telegram_id = message.from_user.id
    lang = await UserRepository.get_language(telegram_id)
    if not lang:
        from bot.keyboards.language import get_language_keyboard
        await message.answer(
            "🇺🇿 Tilni tanlang / Выберите язык:",
            reply_markup=get_language_keyboard(),
        )
        return

    await UserRepository.update_activity(telegram_id)

    file_id: Optional[str] = None
    ext = ".bin"

    if message.voice:
        file_id = message.voice.file_id
        ext = ".ogg"
    elif message.audio:
        file_id = message.audio.file_id
        fname = message.audio.file_name or ""
        ext = Path(fname).suffix.lower() or ".mp3"
    elif message.video:
        file_id = message.video.file_id
        fname = message.video.file_name or ""
        ext = Path(fname).suffix.lower() or ".mp4"
    elif message.video_note:
        file_id = message.video_note.file_id
        ext = ".mp4"
    elif message.document:
        fname = message.document.file_name or ""
        ext = Path(fname).suffix.lower()
        if ext not in SUPPORTED_AUDIO_EXTS and ext not in SUPPORTED_VIDEO_EXTS:
            await message.answer(t("unsupported_file", lang))
            return
        file_id = message.document.file_id

    if not file_id:
        return

    status_msg = await message.answer(t("analyzing_music", lang))
    work_dir = file_manager.create_user_temp_dir(telegram_id) / uuid.uuid4().hex[:8]
    work_dir.mkdir(parents=True, exist_ok=True)
    local_path = work_dir / f"tg_media{ext}"

    try:
        tg_file = await message.bot.get_file(file_id)
        if tg_file.file_size and tg_file.file_size > 20 * 1024 * 1024:
            await status_msg.edit_text(t("video_too_large", lang, max_mb=20))
            return

        await message.bot.download_file(tg_file.file_path, destination=local_path)
        await _run_fingerprinting_pipeline(local_path, work_dir, status_msg, telegram_id, lang)
    except Exception as e:
        logger.error(f"Telegram media recognition error ({telegram_id}): {e}", exc_info=True)
        try:
            await status_msg.edit_text(t("music_error", lang))
        except Exception:
            pass
    finally:
        await file_manager._remove_directory(work_dir)


@router.message(
    F.text,
    lambda m: (
        m.text is not None
        and extract_first_url(m.text) is not None
        and classify_url(extract_first_url(m.text)) != "instagram"
    ),
)
async def handle_non_instagram_url(message: Message) -> None:
    """Recognize music from YouTube, TikTok, SoundCloud, Facebook, X, or handle DRM links."""
    if not message.from_user or not message.text:
        return

    telegram_id = message.from_user.id
    lang = await UserRepository.get_language(telegram_id)
    if not lang:
        from bot.keyboards.language import get_language_keyboard
        await message.answer(
            "🇺🇿 Tilni tanlang / Выберите язык:",
            reply_markup=get_language_keyboard(),
        )
        return

    url = extract_first_url(message.text)
    if not url:
        return

    kind = classify_url(url)
    if kind == "blocked":
        await message.answer(t("invalid_link", lang))
        return
    if kind == "drm":
        await message.answer(t("drm_protected_link", lang))
        return

    await UserRepository.update_activity(telegram_id)
    status_msg = await message.answer(t("analyzing_music", lang))
    work_dir = file_manager.create_user_temp_dir(telegram_id) / uuid.uuid4().hex[:8]
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        dl = await media_downloader.download_audio_for_recognition(url, work_dir)
        if not dl.success or not dl.file_path:
            if dl.is_drm_protected:
                await status_msg.edit_text(t("drm_protected_link", lang))
            elif dl.is_network_error:
                await status_msg.edit_text(t("network_error", lang))
            elif dl.is_unavailable:
                await status_msg.edit_text(t("link_unavailable", lang))
            else:
                await status_msg.edit_text(t("link_unavailable", lang))
            return

        await _run_fingerprinting_pipeline(
            dl.file_path, work_dir, status_msg, telegram_id, lang, source_url=url
        )
    except Exception as e:
        logger.error(f"URL recognition error ({telegram_id}): {e}", exc_info=True)
        try:
            await status_msg.edit_text(t("music_error", lang))
        except Exception:
            pass
    finally:
        await file_manager._remove_directory(work_dir)
