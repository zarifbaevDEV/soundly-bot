"""Handler for /start command and language selection."""

import html
import logging
import os

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, FSInputFile, Message

from bot.config import BASE_DIR, config
from bot.database.repositories import UserRepository
from bot.i18n import t
from bot.keyboards.language import get_language_keyboard

logger = logging.getLogger(__name__)
router = Router(name="start")

_runtime_admin_ids: set[int] = set()


def _get_admin_ids() -> set[int]:
    """Return configured ADMIN_IDs from env plus any runtime-enabled admin IDs."""
    ids = set(_runtime_admin_ids)
    raw = os.getenv("ADMIN_ID", "").strip()
    for part in raw.split(","):
        part = part.strip()
        if part.isdigit():
            ids.add(int(part))
    return ids


async def _notify_admin_new_user(message: Message) -> None:
    """Notify admin(s) when a brand-new user starts the bot."""
    if not message.from_user or not message.bot:
        return
    admin_ids = _get_admin_ids()
    if not admin_ids:
        return

    u = message.from_user
    name = html.escape(u.full_name or "Nomsiz")
    uname = f"@{html.escape(u.username)}" if u.username else "yo'q"
    try:
        stats = await UserRepository.get_stats_summary(limit=1)
        total = stats["total_users"]
    except Exception:
        total = "?"

    text = (
        "🆕 <b>Yangi foydalanuvchi kirdi!</b>\n\n"
        f"👤 Ism: <a href=\"tg://user?id={u.id}\">{name}</a>\n"
        f"🔗 Username: {uname}\n"
        f"🆔 ID: <code>{u.id}</code>\n"
        f"👥 Jami foydalanuvchilar: <b>{total}</b>"
    )
    for aid in admin_ids:
        if aid == u.id:
            continue
        try:
            await message.bot.send_message(aid, text, parse_mode="HTML")
        except Exception as e:
            logger.debug(f"Failed to notify admin {aid}: {e}")


@router.message(CommandStart())
async def cmd_start(message: Message) -> None:
    """Handle /start — always show language selection for new users."""
    if not message.from_user:
        return

    telegram_id = message.from_user.id
    existing_user = await UserRepository.get_by_telegram_id(telegram_id)
    await UserRepository.get_or_create(
        telegram_id,
        username=message.from_user.username,
        full_name=message.from_user.full_name,
    )
    if existing_user is None:
        await _notify_admin_new_user(message)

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
    await UserRepository.get_or_create(
        telegram_id,
        username=callback.from_user.username,
        full_name=callback.from_user.full_name,
    )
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


def _is_admin(telegram_id: int) -> bool:
    """Check ADMIN_ID env var; if unset, allow owner access."""
    admin_id_raw = os.getenv("ADMIN_ID", "").strip()
    if not admin_id_raw:
        return True
    allowed = {x.strip() for x in admin_id_raw.split(",") if x.strip()}
    return str(telegram_id) in allowed


@router.message(Command("stats", "users"))
async def cmd_stats(message: Message) -> None:
    """Show bot usage statistics and list of users from SQLite database."""
    if not message.from_user:
        return
    if not _is_admin(message.from_user.id):
        return

    stats = await UserRepository.get_stats_summary(limit=30)

    lines = [
        "📊 <b>Bot Statistikasi (bot.db)</b>",
        "",
        f"👥 Jami foydalanuvchilar: <b>{stats['total_users']}</b>",
        f"🟢 Bugun faol: <b>{stats['active_today']}</b>",
        f"📥 Jami so'rovlar: <b>{stats['total_requests']}</b>",
        f"🎵 Topilgan musiqalar: <b>{stats['total_music']}</b>",
        "",
        "<b>So'nggi foydalanuvchilar:</b>",
    ]

    for idx, (u, req_count) in enumerate(stats["users"], 1):
        name = html.escape(u.full_name or "Nomsiz")
        uname = f"@{html.escape(u.username)}" if u.username else "—"
        lang_tag = u.language or "—"
        last_dt = u.last_activity.strftime("%d.%m %H:%M") if u.last_activity else "—"
        lines.append(
            f"{idx}. <a href=\"tg://user?id={u.telegram_id}\">{name}</a> ({uname}) | "
            f"<code>{u.telegram_id}</code> | {lang_tag} | {req_count} ta so'rov | {last_dt}"
        )

    if not os.getenv("ADMIN_ID", "").strip():
        lines.append(
            f"\n💡 <i>Sizning ID: <code>{message.from_user.id}</code> — faqat o'zingiz ko'rishingiz uchun Railway Variables ga <code>ADMIN_ID={message.from_user.id}</code> qo'shishingiz mumkin.</i>"
        )

    await message.answer("\n".join(lines), parse_mode="HTML")


@router.message(Command("db"))
async def cmd_db(message: Message) -> None:
    """Send the SQLite bot.db file directly to the admin."""
    if not message.from_user:
        return
    if not _is_admin(message.from_user.id):
        return

    db_path = BASE_DIR / "bot.db"
    if not db_path.exists():
        await message.answer(f"ℹ️ Hozircha SQLite fayli topilmadi (DATABASE_URL: {config.db.url.split('@')[-1]}).")
        return

    try:
        from sqlalchemy import text
        from bot.database.database import engine
        async with engine.begin() as conn:
            await conn.execute(text("PRAGMA wal_checkpoint(TRUNCATE);"))
    except Exception:
        pass

    await message.answer_document(
        document=FSInputFile(str(db_path), filename="bot.db"),
        caption="🗄 <b>bot.db</b> (SQLite3 bazasi)",
        parse_mode="HTML",
    )


@router.message(Command("notify"))
async def cmd_notify(message: Message) -> None:
    """Enable instant new-user notifications for this admin chat."""
    if not message.from_user:
        return
    if not _is_admin(message.from_user.id):
        return

    _runtime_admin_ids.add(message.from_user.id)
    await message.answer(
        "🔔 <b>Yangi foydalanuvchi xabarnomalari yoqildi!</b>\n\n"
        "Endi botga yangi odam kirsa, sizga darhol ismi va <code>@username</code> i yuboriladi.\n\n"
        f"💡 Doimiy ishlashi uchun Railway Variables ga:\n"
        f"<code>ADMIN_ID={message.from_user.id}</code>\n"
        "qilib qo'shib qo'yishingiz mumkin.",
        parse_mode="HTML",
    )
