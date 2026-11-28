"""Rate limiter middleware using Redis or in-memory fallback."""

import asyncio
import logging
import time
from collections import defaultdict
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery, TelegramObject

from bot.config import config

logger = logging.getLogger(__name__)


class RateLimiter:
    """In-memory rate limiter (Redis-backed version can be swapped in)."""

    def __init__(
        self,
        max_requests: int = 10,
        window_seconds: int = 60,
    ):
        self.max_requests = max_requests
        self.window = window_seconds
        self._requests: Dict[int, list] = defaultdict(list)
        self._lock = asyncio.Lock()

    async def is_limited(self, user_id: int) -> Tuple[bool, int]:
        """
        Check if user is rate limited.

        Returns:
            (is_limited, seconds_until_available)
        """
        async with self._lock:
            now = time.time()
            # Clean old entries
            self._requests[user_id] = [
                ts for ts in self._requests[user_id]
                if now - ts < self.window
            ]

            if len(self._requests[user_id]) >= self.max_requests:
                oldest = self._requests[user_id][0]
                wait_seconds = int(self.window - (now - oldest)) + 1
                return True, wait_seconds

            self._requests[user_id].append(now)
            return False, 0


class RateLimitMiddleware(BaseMiddleware):
    """Aiogram middleware for rate limiting."""

    def __init__(self):
        self.limiter = RateLimiter(
            max_requests=config.rate_limit.max_requests,
            window_seconds=config.rate_limit.window_seconds,
        )

    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        # Extract user_id from event
        user_id = None
        if isinstance(event, Message):
            user_id = event.from_user.id if event.from_user else None
        elif isinstance(event, CallbackQuery):
            user_id = event.from_user.id if event.from_user else None

        if user_id:
            is_limited, wait_seconds = await self.limiter.is_limited(user_id)
            if is_limited:
                from bot.i18n import t
                from bot.database.repositories import UserRepository

                lang = await UserRepository.get_language(user_id) or "uz"
                text = t("rate_limited", lang, seconds=wait_seconds)

                if isinstance(event, Message):
                    await event.answer(text)
                elif isinstance(event, CallbackQuery):
                    await event.answer(text, show_alert=True)

                return  # Block the handler

        return await handler(event, data)
