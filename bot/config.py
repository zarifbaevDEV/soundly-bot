import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
TEMP_DIR = BASE_DIR / "temp"
TEMP_DIR.mkdir(exist_ok=True)


@dataclass
class BotConfig:
    token: str = field(default_factory=lambda: os.getenv("BOT_TOKEN", ""))


@dataclass
class DatabaseConfig:
    url: str = field(default_factory=lambda: os.getenv(
        "DATABASE_URL",
        f"sqlite+aiosqlite:///{BASE_DIR / 'bot.db'}"
    ))


@dataclass
class RedisConfig:
    url: str = field(default_factory=lambda: os.getenv("REDIS_URL", "redis://localhost:6379/0"))


@dataclass
class ACRCloudConfig:
    host: str = field(default_factory=lambda: os.getenv("ACRCLOUD_HOST", ""))
    access_key: str = field(default_factory=lambda: os.getenv("ACRCLOUD_ACCESS_KEY", ""))
    access_secret: str = field(default_factory=lambda: os.getenv("ACRCLOUD_ACCESS_SECRET", ""))


@dataclass
class AudDConfig:
    api_token: str = field(default_factory=lambda: os.getenv("AUDD_API_TOKEN", ""))


@dataclass
class InstagramConfig:
    rapidapi_key: str = field(default_factory=lambda: os.getenv("RAPIDAPI_KEY", ""))
    proxy_url: str = field(default_factory=lambda: os.getenv("INSTAGRAM_PROXY", ""))


@dataclass
class RateLimitConfig:
    max_requests: int = field(default_factory=lambda: int(os.getenv("RATE_LIMIT_REQUESTS", "30")))
    window_seconds: int = field(default_factory=lambda: int(os.getenv("RATE_LIMIT_WINDOW", "60")))


@dataclass
class FileLimitConfig:
    max_video_size_mb: int = field(default_factory=lambda: int(os.getenv("MAX_VIDEO_SIZE_MB", "50")))
    max_audio_size_mb: int = field(default_factory=lambda: int(os.getenv("MAX_AUDIO_SIZE_MB", "10")))

    @property
    def max_video_size_bytes(self) -> int:
        return self.max_video_size_mb * 1024 * 1024

    @property
    def max_audio_size_bytes(self) -> int:
        return self.max_audio_size_mb * 1024 * 1024


@dataclass
class Config:
    bot: BotConfig = field(default_factory=BotConfig)
    db: DatabaseConfig = field(default_factory=DatabaseConfig)
    redis: RedisConfig = field(default_factory=RedisConfig)
    acrcloud: ACRCloudConfig = field(default_factory=ACRCloudConfig)
    audd: AudDConfig = field(default_factory=AudDConfig)
    instagram: InstagramConfig = field(default_factory=InstagramConfig)
    rate_limit: RateLimitConfig = field(default_factory=RateLimitConfig)
    file_limit: FileLimitConfig = field(default_factory=FileLimitConfig)
    cleanup_interval: int = field(default_factory=lambda: int(os.getenv("CLEANUP_INTERVAL", "3600")))
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO"))
    temp_dir: Path = TEMP_DIR


config = Config()
