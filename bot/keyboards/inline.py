"""Inline keyboards for music results — numbered track buttons like @songfastbot."""

from typing import List

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.services.youtube_downloader import YouTubeTrack


def get_track_list_keyboard(
    tracks: List[YouTubeTrack],
    lang: str,
    session_id: str,
) -> InlineKeyboardMarkup:
    """
    Create inline keyboard with numbered track buttons.

    Layout:
      🎬 Video
      [ 1 ] [ 2 ] [ 3 ] [ 4 ] [ 5 ]
    """
    keyboard = []

    # Video button (downloads video of first track)
    if lang == "ru":
        video_text = "🎬 Видео"
    else:
        video_text = "🎬 Video"

    keyboard.append([
        InlineKeyboardButton(
            text=video_text,
            callback_data=f"dlvid:{session_id}:0",
        )
    ])

    # Number buttons in a single row
    number_buttons = []
    for i in range(len(tracks)):
        number_buttons.append(
            InlineKeyboardButton(
                text=str(i + 1),
                callback_data=f"dlaudio:{session_id}:{i}",
            )
        )
        # Max 5 buttons per row
        if len(number_buttons) == 5:
            keyboard.append(number_buttons)
            number_buttons = []

    if number_buttons:
        keyboard.append(number_buttons)

    return InlineKeyboardMarkup(inline_keyboard=keyboard)


def get_no_music_keyboard(lang: str) -> InlineKeyboardMarkup:
    """Keyboard shown when no music is found."""
    if lang == "ru":
        text = "🔄 Попробовать ещё раз"
    else:
        text = "🔄 Qayta urinish"

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=text, callback_data="retry")]
        ]
    )
