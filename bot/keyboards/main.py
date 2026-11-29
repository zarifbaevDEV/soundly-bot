"""Action selection keyboards (video download / music find)."""

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def get_action_keyboard(lang: str, instagram_url: str) -> InlineKeyboardMarkup:
    """Create action selection inline keyboard after link is received."""
    if lang == "ru":
        video_text = "📥 Скачать (Видео / Фото)"
        music_text = "🎵 Найти музыку"
    else:
        video_text = "📥 Yuklab olish (Video / Rasm)"
        music_text = "🎵 Musiqani topish"

    # Encode URL hash into callback data to link action to URL
    url_hash = str(hash(instagram_url) & 0xFFFFFFFF)

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=video_text,
                    callback_data=f"action:video:{url_hash}",
                ),
            ],
            [
                InlineKeyboardButton(
                    text=music_text,
                    callback_data=f"action:music:{url_hash}",
                ),
            ],
        ]
    )
