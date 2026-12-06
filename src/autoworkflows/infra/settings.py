"""Process settings, read from environment variables (and a local .env if present)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # all: API plus worker/scheduler loops in one process. api or worker: only that half.
    aw_role: Literal["all", "api", "worker"] = "all"
    # Owner URL (the migration user), async SQLAlchemy form, e.g. postgresql+asyncpg://user:pass@host:5432/db.
    # Alembic uses it directly. The app connects through the aw_api / aw_engine roles derived below.
    database_url: str
    aw_api_db_password: str = "aw_api_dev"
    aw_engine_db_password: str = "aw_engine_dev"
    spa_dist_dir: Path = Path("frontend/dist")
    # Base of links in outbound email, e.g. the verification link.
    public_base_url: str = "http://localhost:8000"
    log_level: str = "INFO"
    port: int = 8000
    # The RSS watchdog logs a WARNING when resident memory exceeds this many MB.
    rss_warn_mb: int = 250
    rss_check_interval_s: float = 30.0
    # Live Run streams (spec "SSE for a Run"): a ": ping" comment every sse_ping_s seconds, the
    # server closes a stream after sse_max_stream_s, and each Workspace may hold at most
    # sse_max_streams_per_workspace streams open in this process.
    sse_ping_s: float = 15.0
    sse_max_stream_s: float = 240.0
    sse_max_streams_per_workspace: int = 5

    @property
    def api_database_url(self) -> str:
        """URL for the request path: role aw_api, RLS enforced."""
        return _with_role(self.database_url, "aw_api", self.aw_api_db_password)

    @property
    def engine_database_url(self) -> str:
        """URL for the engine's queue and scheduler: role aw_engine, BYPASSRLS."""
        return _with_role(self.database_url, "aw_engine", self.aw_engine_db_password)


def _with_role(url: str, username: str, password: str) -> str:
    return (
        make_url(url)
        .set(username=username, password=password)
        .render_as_string(hide_password=False)
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
