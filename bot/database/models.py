"""Database models for the Instagram Bot."""

import enum
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    """Base class for all database models."""
    pass


class RequestType(str, enum.Enum):
    VIDEO = "video"
    MUSIC = "music"


class ProcessingStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    telegram_id = Column(BigInteger, unique=True, nullable=False, index=True)
    username = Column(String(255), nullable=True)
    full_name = Column(String(255), nullable=True)
    language = Column(String(5), nullable=True, default=None)
    first_seen = Column(DateTime(timezone=True), server_default=func.now())
    last_activity = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    requests = relationship("Request", back_populates="user", lazy="selectin")
    music_history = relationship("MusicHistory", back_populates="user", lazy="selectin")

    def __repr__(self) -> str:
        return f"<User(telegram_id={self.telegram_id}, lang={self.language})>"


class Request(Base):
    __tablename__ = "requests"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    instagram_url = Column(Text, nullable=False)
    request_type = Column(Enum(RequestType), nullable=False)
    processing_status = Column(Enum(ProcessingStatus), nullable=False, default=ProcessingStatus.PENDING)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True), nullable=True)

    user = relationship("User", back_populates="requests")

    def __repr__(self) -> str:
        return f"<Request(id={self.id}, type={self.request_type}, status={self.processing_status})>"


class MusicHistory(Base):
    __tablename__ = "music_history"

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    artist = Column(String(255), nullable=True)
    track_name = Column(String(255), nullable=True)
    album = Column(String(255), nullable=True)
    instagram_url = Column(Text, nullable=True)
    recognized_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="music_history")

    def __repr__(self) -> str:
        return f"<MusicHistory(artist={self.artist}, track={self.track_name})>"
