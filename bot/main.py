"""
Instagram Video & Music Finder Bot

Main entry point — initializes all components and starts polling.
"""

import asyncio
import logging
import signal
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from bot.config import config
try:
    import static_ffmpeg
    static_ffmpeg.add_paths()
except ImportError:
    pass

from bot.database.database import close_db, init_db
from bot.handlers import instagram, language, music, recognition, start, video
from bot.i18n import load_locales
from bot.middlewares import RateLimitMiddleware
from bot.utils.file_manager import periodic_cleanup
from bot.utils.logger import setup_logging

logger = logging.getLogger(__name__)


def create_bot() -> Bot:
    """Create and configure the Telegram Bot instance."""
    if not config.bot.token:
        logger.critical("BOT_TOKEN is not set! Add it to your .env file.")
        sys.exit(1)

    return Bot(
        token=config.bot.token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )


def create_dispatcher() -> Dispatcher:
    """Create and configure the Dispatcher with all routers and middleware."""
    dp = Dispatcher()

    # Register rate limit middleware
    dp.message.middleware(RateLimitMiddleware())
    dp.callback_query.middleware(RateLimitMiddleware())

    # Register routers (order matters — specific handlers first)
    dp.include_router(start.router)
    dp.include_router(language.router)
    dp.include_router(video.router)
    dp.include_router(music.router)
    dp.include_router(recognition.router)
    # Instagram handler must be last (it catches all remaining text messages)
    dp.include_router(instagram.router)

    return dp


async def on_startup(bot: Bot) -> None:
    """Actions to perform on bot startup."""
    # Initialize database
    await init_db()
    logger.info("Database initialized.")

    # Load translations
    load_locales()
    logger.info("Translations loaded.")

    # Get bot info
    bot_info = await bot.get_me()
    logger.info(f"Bot started: @{bot_info.username} ({bot_info.full_name})")


async def on_shutdown(bot: Bot) -> None:
    """Actions to perform on bot shutdown."""
    await close_db()
    logger.info("Bot shutdown complete.")


async def main() -> None:
    """Main function — starts the bot."""
    # Setup logging
    setup_logging()
    logger.info("Starting Instagram Video & Music Bot...")

    # Validate critical config
    if not config.bot.token:
        logger.critical("BOT_TOKEN is not configured. See .env.example")
        sys.exit(1)

    logger.info("Music recognition: Shazam (shazamio) enabled by default (no API key needed).")

    if config.acrcloud.access_key and config.acrcloud.access_secret:
        logger.info("ACRCloud fallback enabled.")
    if config.audd.api_token:
        logger.info("AudD fallback enabled.")
    if config.instagram.rapidapi_key:
        logger.info("RapidAPI fallback enabled for Instagram downloads.")

    # Create bot and dispatcher
    bot = create_bot()
    dp = create_dispatcher()

    # Register startup/shutdown hooks
    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    # Start background cleanup task
    cleanup_task = asyncio.create_task(periodic_cleanup(config.cleanup_interval))

    try:
        # Start polling
        logger.info("Bot is now polling for updates...")
        await dp.start_polling(bot, allowed_updates=["message", "callback_query"])
    finally:
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped.")
