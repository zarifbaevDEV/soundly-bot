"""Database engine and session management."""

import logging
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from bot.config import config
from bot.database.models import Base

logger = logging.getLogger(__name__)

# Handle SQLite vs PostgreSQL engine arguments
connect_args = {}
if "sqlite" in config.db.url:
    connect_args["check_same_thread"] = False
    engine = create_async_engine(
        config.db.url,
        echo=False,
        connect_args=connect_args,
    )
else:
    engine = create_async_engine(
        config.db.url,
        echo=False,
        pool_size=20,
        max_overflow=10,
        pool_pre_ping=True,
    )

async_session = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def init_db() -> None:
    """Create all database tables and ensure lightweight column migrations."""
    from sqlalchemy import text

    async with engine.begin() as conn:
        if "sqlite" in config.db.url:
            await conn.execute(text("PRAGMA journal_mode=WAL;"))
            await conn.execute(text("PRAGMA synchronous=NORMAL;"))
        await conn.run_sync(Base.metadata.create_all)
        # Lightweight column migration for existing SQLite/Postgres databases
        for col_name in ("username", "full_name"):
            try:
                await conn.execute(text(f"ALTER TABLE users ADD COLUMN {col_name} VARCHAR(255)"))
            except Exception:
                pass
    logger.info("Database tables created successfully.")


async def close_db() -> None:
    """Close the database engine."""
    await engine.dispose()
    logger.info("Database connection closed.")


@asynccontextmanager
async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """Get an async database session."""
    async with async_session() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
