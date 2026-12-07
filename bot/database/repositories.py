"""Database repository layer for CRUD operations."""

import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from bot.database.database import get_session
from bot.database.models import MusicHistory, ProcessingStatus, Request, RequestType, User

logger = logging.getLogger(__name__)


class UserRepository:
    """Repository for User operations."""

    @staticmethod
    async def get_or_create(
        telegram_id: int,
        username: Optional[str] = None,
        full_name: Optional[str] = None,
    ) -> User:
        """Get existing user or create a new one, updating profile info."""
        async with get_session() as session:
            result = await session.execute(
                select(User).where(User.telegram_id == telegram_id)
            )
            user = result.scalar_one_or_none()

            if user is None:
                user = User(
                    telegram_id=telegram_id,
                    username=username,
                    full_name=full_name,
                )
                session.add(user)
                await session.flush()
                logger.info(f"New user created: {telegram_id} ({full_name or username or 'no name'})")
            else:
                user.last_activity = datetime.now(timezone.utc)
                if username is not None:
                    user.username = username
                if full_name is not None:
                    user.full_name = full_name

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
    async def update_activity(
        telegram_id: int,
        username: Optional[str] = None,
        full_name: Optional[str] = None,
    ) -> None:
        """Update user's last activity timestamp and profile info."""
        async with get_session() as session:
            values: dict = {"last_activity": datetime.now(timezone.utc)}
            if username is not None:
                values["username"] = username
            if full_name is not None:
                values["full_name"] = full_name
            await session.execute(
                update(User)
                .where(User.telegram_id == telegram_id)
                .values(**values)
            )

    @staticmethod
    async def get_stats_summary(limit: int = 30) -> dict:
        """Get total users, active today, request counts, and recent users."""
        async with get_session() as session:
            total_users = (await session.execute(select(func.count(User.id)))).scalar() or 0
            total_requests = (await session.execute(select(func.count(Request.id)))).scalar() or 0
            total_music = (await session.execute(select(func.count(MusicHistory.id)))).scalar() or 0

            today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
            active_today = (
                await session.execute(
                    select(func.count(User.id)).where(User.last_activity >= today_start)
                )
            ).scalar() or 0

            req_counts_sub = (
                select(Request.user_id, func.count(Request.id).label("req_count"))
                .group_by(Request.user_id)
                .subquery()
            )
            stmt = (
                select(User, func.coalesce(req_counts_sub.c.req_count, 0))
                .outerjoin(req_counts_sub, User.id == req_counts_sub.c.user_id)
                .order_by(User.last_activity.desc())
                .limit(limit)
            )
            rows = (await session.execute(stmt)).all()

            return {
                "total_users": total_users,
                "active_today": active_today,
                "total_requests": total_requests,
                "total_music": total_music,
                "users": rows,
            }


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
