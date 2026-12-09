"""Handler for Instagram link messages AND song name text search."""

import logging
import time

from aiogram import Router
from aiogram.types import Message

from bot.database.repositories import UserRepository
from bot.i18n import t
from bot.keyboards.main import get_action_keyboard
from bot.utils.validators import extract_instagram_url, is_valid_instagram_url

logger = logging.getLogger(__name__)
router = Router(name="instagram")

# Store pending URLs — does NOT pop on get (both video and music buttons need it)
_pending_urls: dict = {}


def store_pending_url(user_id: int, url_hash: str, url: str) -> None:
    key = f"{user_id}:{url_hash}"
    _pending_urls[key] = (url, time.time())
    # Clean old entries (older than 10 minutes)
    _cleanup_old_urls()


def get_pending_url(user_id: int, url_hash: str) -> str | None:
    key = f"{user_id}:{url_hash}"
    entry = _pending_urls.get(key)
    if entry:
        return entry[0]
    return None


def _cleanup_old_urls():
    """Remove URLs older than 10 minutes."""
    now = time.time()
    to_remove = [k for k, (_, ts) in _pending_urls.items() if now - ts > 600]
    for k in to_remove:
        _pending_urls.pop(k, None)


@router.message()
async def handle_text_message(message: Message) -> None:
    """Handle any text — Instagram URL or song name."""
    if not message.from_user or not message.text:
        return

    telegram_id = message.from_user.id
    text = message.text.strip()

    # Check language
    lang = await UserRepository.get_language(telegram_id)
    if not lang:
        from bot.keyboards.language import get_language_keyboard
        await message.answer(
            "🇺🇿 Tilni tanlang / Выберите язык:",
            reply_markup=get_language_keyboard(),
        )
        return

    await UserRepository.update_activity(
        telegram_id,
        username=message.from_user.username,
        full_name=message.from_user.full_name,
    )

    # Instagram URL?
    url = extract_instagram_url(text)
    if url and is_valid_instagram_url(url):
        url_hash = str(hash(url) & 0xFFFFFFFF)
        store_pending_url(telegram_id, url_hash, url)
        await message.answer(
            t("link_accepted", lang),
            reply_markup=get_action_keyboard(lang, url),
        )
        return

    # Ignore unknown slash commands so they aren't searched as song names
    if text.startswith("/"):
        return

    # Don't treat unrecognized URLs as song names
    if text.startswith(("http://", "https://", "www.")):
        await message.answer(t("invalid_link", lang))
        return

    # Song name search
    if len(text) < 2:
        return

    from bot.handlers.music import do_song_search
    await do_song_search(message, telegram_id, text, lang)
