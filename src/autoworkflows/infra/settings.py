"""Process settings, read from environment variables (and a local .env if present)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # all: API plus worker/scheduler loops in one process. api or worker: only that half.
    aw_role: Literal["all", "api", "worker"] = "all"
    # Async SQLAlchemy URL, e.g. postgresql+asyncpg://user:pass@host:5432/db
    database_url: str
    spa_dist_dir: Path = Path("frontend/dist")
    log_level: str = "INFO"
    port: int = 8000


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
