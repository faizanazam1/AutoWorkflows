"""Process settings, read from environment variables (and a local .env if present)."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

from autoworkflows.domain.quotas import EmailBudget, Quotas


def _quota(default: int) -> Any:
    """A quota field: a positive int, at most 10x its default. There is no unlimited value
    (ADR-0010), so an out-of-range env var fails at startup. Env name: AW_QUOTA_<FIELD>."""
    return Field(default=default, ge=1, le=10 * default)


# Host names that always reach the API and the SPA.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "[::1]"})

# The development keyring. It is public (it is in this repository), so it must never protect real
# credentials. It is not a default: docker-compose, .env.example and the tests set it explicitly.
DEV_SECRET_KEYS = "v1:REVWLU9OTFktYXV0b3dvcmtmbG93cy1rZXktdjEhISE="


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
    # Base of the Wait resume URLs the app hands out.
    public_base_url: str = "http://localhost:8000"
    # Extra Host header values the API and the SPA accept, besides localhost, 127.0.0.1 and [::1]
    # (a protection against DNS rebinding). Comma separated, e.g. "myhost.local,10.0.0.5". Env name:
    # AW_ALLOWED_HOSTS. A port in the request's Host header is ignored when matching.
    aw_allowed_hosts: str = ""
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
    # Graceful shutdown (ticket 25): once the worker is told to stop it claims nothing more and
    # waits this many seconds for its running Steps. Those still running then are abandoned, and
    # their leases lapse so another worker recovers them.
    shutdown_grace_s: float = Field(default=25.0, gt=0)
    # Credential encryption keyring: "vN:<base64 32 bytes>,...". The first key encrypts, all keys
    # decrypt (infra/crypto.py). No default: an unset SECRET_KEYS fails startup, so the app can
    # never silently encrypt with the public development key (docs/local.md).
    secret_keys: str = ""
    # Per-Workspace quotas (spec "Outbound integrations and protection"). Stored here; each is
    # enforced by the ticket that owns its resource, except those in quotas() below.
    aw_quota_workflows: int = _quota(10)
    aw_quota_nodes_per_workflow: int = _quota(30)
    aw_quota_runs_per_day: int = _quota(200)
    aw_quota_steps_per_day: int = _quota(2000)
    aw_quota_http_per_min: int = _quota(30)
    aw_quota_emails_per_day: int = _quota(10)
    aw_quota_discord_per_min: int = _quota(20)
    aw_quota_webhook_per_min: int = _quota(60)
    aw_quota_loop_items: int = _quota(100)
    aw_quota_min_schedule_interval_s: int = _quota(300)
    aw_quota_max_run_timeout_s: int = _quota(604800)
    # Platform-wide email budget per UTC day (spec "Email"): 250 for Workflow emails, and 50 kept
    # for account email (sign-up, verification, password reset). Both are counted in the database.
    aw_platform_emails_workflow_per_day: int = _quota(250)
    aw_platform_emails_account_per_day: int = _quota(50)
    # Brevo's HTTPS API is the email backend. Without a key, email goes to the log.
    brevo_api_key: SecretStr | None = None
    brevo_base_url: str = "https://api.brevo.com"
    # The platform sender. It must be a sender verified with Brevo.
    email_from_address: str = "noreply@example.com"
    email_from_name: str = "AutoWorkflows"
    email_reply_to: str | None = None
    # The free database's size cap in bytes (spec "Data limits and storage"). The space guard
    # (infra/storage.py) compares pg_database_size with it: above 70 % retention drops to 2 days
    # and no Guest Workspaces are created, above 90 % new Runs get 503.
    db_storage_budget: int = Field(default=500 * 1024 * 1024, gt=0)
    # Tests only: replaces the measured size, so a test can sit at any fraction of the budget.
    # Its env name says so, so it cannot be mistaken for a real setting; never set it outside tests.
    db_storage_used_override: int | None = Field(
        default=None, validation_alias="AW_TEST_ONLY_DB_STORAGE_USED_BYTES"
    )
    # Rows the prune Job deletes per transaction (spec: 1,000).
    prune_batch_size: int = Field(default=1000, ge=1)

    @property
    def allowed_hosts(self) -> frozenset[str]:
        """Host names the API and the SPA answer to (lower case, no port)."""
        extra = {h.strip().lower() for h in self.aw_allowed_hosts.split(",") if h.strip()}
        return LOCAL_HOSTS | extra

    def quotas(self) -> Quotas:
        return Quotas(
            workflows=self.aw_quota_workflows,
            nodes_per_workflow=self.aw_quota_nodes_per_workflow,
            runs_per_day=self.aw_quota_runs_per_day,
            steps_per_day=self.aw_quota_steps_per_day,
            http_per_min=self.aw_quota_http_per_min,
            emails_per_day=self.aw_quota_emails_per_day,
            discord_per_min=self.aw_quota_discord_per_min,
            webhook_per_min=self.aw_quota_webhook_per_min,
            loop_items=self.aw_quota_loop_items,
            min_schedule_interval_s=self.aw_quota_min_schedule_interval_s,
            max_run_timeout_s=self.aw_quota_max_run_timeout_s,
        )

    def email_budget(self) -> EmailBudget:
        return EmailBudget(
            workflow_per_day=self.aw_platform_emails_workflow_per_day,
            account_per_day=self.aw_platform_emails_account_per_day,
        )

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
