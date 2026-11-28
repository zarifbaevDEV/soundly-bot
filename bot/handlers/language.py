"""Handler for /language command — change language."""

import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from bot.database.repositories import UserRepository
from bot.i18n import t
from bot.keyboards.language import get_language_keyboard

logger = logging.getLogger(__name__)
router = Router(name="language")


@router.message(Command("language"))
async def cmd_language(message: Message) -> None:
    """Handle /language command — show language selection."""
    if not message.from_user:
        return

    # Ensure user exists
    await UserRepository.get_or_create(message.from_user.id)

    await message.answer(
        t("choose_language"),
        reply_markup=get_language_keyboard(),
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    """Handle /help command."""
    if not message.from_user:
        return

    lang = await UserRepository.get_language(message.from_user.id) or "uz"
    await message.answer(t("help_text", lang))
