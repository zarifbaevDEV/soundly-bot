"""Database repository layer for CRUD operations."""

import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.database import get_session
from bot.database.models import MusicHistory, ProcessingStatus, Request, RequestType, User

logger = logging.getLogger(__name__)


class UserRepository:
    """Repository for User operations."""

    @staticmethod
    async def get_or_create(telegram_id: int) -> User:
        """Get existing user or create a new one."""
        async with get_session() as session:
            result = await session.execute(
                select(User).where(User.telegram_id == telegram_id)
            )
            user = result.scalar_one_or_none()

            if user is None:
                user = User(telegram_id=telegram_id)
                session.add(user)
                await session.flush()
                logger.info(f"New user created: {telegram_id}")
            else:
                user.last_activity = datetime.now(timezone.utc)

            return user

    @staticmethod
    async def get_by_telegram_id(telegram_id: int) -> Optional[User]:
        """Get user by Telegram ID."""
        async with get_session() as session:
            result = await session.execute(
                select(User).where(User.telegram_id == telegram_id)
            )
            return result.scalar_one_or_none()

    @staticmethod
    async def get_language(telegram_id: int) -> Optional[str]:
        """Get user's preferred language."""
        async with get_session() as session:
            result = await session.execute(
                select(User.language).where(User.telegram_id == telegram_id)
            )
            return result.scalar_one_or_none()

    @staticmethod
    async def set_language(telegram_id: int, language: str) -> None:
        """Set user's preferred language."""
        async with get_session() as session:
            await session.execute(
                update(User)
                .where(User.telegram_id == telegram_id)
                .values(language=language, last_activity=datetime.now(timezone.utc))
            )

    @staticmethod
    async def update_activity(telegram_id: int) -> None:
        """Update user's last activity timestamp."""
        async with get_session() as session:
            await session.execute(
                update(User)
                .where(User.telegram_id == telegram_id)
                .values(last_activity=datetime.now(timezone.utc))
            )


class RequestRepository:
    """Repository for Request operations."""

    @staticmethod
    async def create(
        user_id: int,
        instagram_url: str,
        request_type: RequestType,
    ) -> Request:
        """Create a new request record."""
        async with get_session() as session:
            request = Request(
                user_id=user_id,
                instagram_url=instagram_url,
                request_type=request_type,
                processing_status=ProcessingStatus.PENDING,
            )
            session.add(request)
            await session.flush()
            return request

    @staticmethod
    async def update_status(
        request_id: int,
        status: ProcessingStatus,
        error_message: Optional[str] = None,
    ) -> None:
        """Update request processing status."""
        async with get_session() as session:
            values = {"processing_status": status}
            if status == ProcessingStatus.COMPLETED:
                values["completed_at"] = datetime.now(timezone.utc)
            if error_message:
                values["error_message"] = error_message
            await session.execute(
                update(Request).where(Request.id == request_id).values(**values)
            )


class MusicHistoryRepository:
    """Repository for MusicHistory operations."""

    @staticmethod
    async def create(
        user_id: int,
        artist: Optional[str] = None,
        track_name: Optional[str] = None,
        album: Optional[str] = None,
        instagram_url: Optional[str] = None,
    ) -> MusicHistory:
        """Create a new music history record."""
        async with get_session() as session:
            record = MusicHistory(
                user_id=user_id,
                artist=artist,
                track_name=track_name,
                album=album,
                instagram_url=instagram_url,
            )
            session.add(record)
            await session.flush()
            return record
