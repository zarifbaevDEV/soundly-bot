"""Handler for /start command and language selection."""

import logging

from aiogram import F, Router
from aiogram.filters import CommandStart
from aiogram.types import CallbackQuery, Message

from bot.database.repositories import UserRepository
from bot.i18n import t
from bot.keyboards.language import get_language_keyboard

logger = logging.getLogger(__name__)
router = Router(name="start")


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    """Handle /start — always show language selection for new users."""
    if not message.from_user:
        return

    telegram_id = message.from_user.id
    await UserRepository.get_or_create(telegram_id)

    existing_lang = await UserRepository.get_language(telegram_id)

    if existing_lang:
        from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
        btn_text = "🌐 Изменить язык" if existing_lang == "ru" else "🌐 Tilni o'zgartirish"
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text=btn_text, callback_data="change_lang")]]
        )
        await message.answer(t("welcome", existing_lang), reply_markup=kb)
    else:
        # New user — show language keyboard
        await message.answer(
            "🇺🇿 Tilni tanlang / Выберите язык:",
            reply_markup=get_language_keyboard(),
        )


@router.callback_query(F.data == "change_lang")
async def on_change_lang(callback: CallbackQuery) -> None:
    """Show language selection keyboard."""
    if not callback.message:
        return
    await callback.message.edit_text(
        "🇺🇿 Tilni tanlang / Выберите язык:",
        reply_markup=get_language_keyboard(),
    )
    await callback.answer()


@router.callback_query(F.data.startswith("lang:"))
async def on_language_selected(callback: CallbackQuery) -> None:
    """Handle language selection."""
    if not callback.from_user or not callback.data or not callback.message:
        return

    lang = callback.data.split(":")[1]
    if lang not in ("uz", "ru"):
        lang = "uz"

    telegram_id = callback.from_user.id
    await UserRepository.get_or_create(telegram_id)
    await UserRepository.set_language(telegram_id, lang)

    logger.info(f"User {telegram_id} selected language: {lang}")

    # Delete the language selection message
    try:
        await callback.message.delete()
    except Exception:
        pass

    # Send welcome
    await callback.message.answer(t("welcome", lang))
    await callback.answer()
