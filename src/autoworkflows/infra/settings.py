"""Process settings, read from environment variables (and a local .env if present)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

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
    # A hosted provider's URL (postgres://...?sslmode=require, as Neon gives it) is accepted as is:
    # see normalize_database_url.
    database_url: str
    aw_api_db_password: str = "aw_api_dev"
    aw_engine_db_password: str = "aw_engine_dev"
    spa_dist_dir: Path = Path("frontend/dist")
    # Base of the webhook and Wait resume URLs the app hands out. Empty means
    # http://localhost:<port>, so the URLs are right whatever port the app runs on.
    public_base_url: str = ""
    # Extra Host header values the API and the SPA accept, besides localhost, 127.0.0.1 and [::1]
    # (a protection against DNS rebinding). Comma separated, e.g. "myhost.local,10.0.0.5". Env name:
    # AW_ALLOWED_HOSTS. A port in the request's Host header is ignored when matching.
    aw_allowed_hosts: str = ""
    # Hosted preview only (docs/deploy.md, ADR-0016). When set, every request except /hooks/ and
    # the health check must carry this value in the X-AW-Proxy-Secret header, which the Cloudflare
    # Pages Function adds. Unset (the local default): no such check.
    aw_proxy_secret: SecretStr | None = None
    # Hosted preview only (ADR-0017). With both set, every request except /hooks/ and the health
    # check must carry a valid Cloudflare Access token, and each signed-in email gets its own
    # Workspace. The team domain is e.g. "myteam.cloudflareaccess.com"; the audience is the Access
    # application's AUD tag. Unset (the local default): the one local Workspace, as before.
    aw_access_team_domain: str | None = None
    aw_access_aud: str | None = None
    log_level: str = "INFO"
    port: int = 8000
    # Live Run streams (spec "SSE for a Run"): a ": ping" comment every sse_ping_s seconds. The
    # server never closes a stream on a timer.
    sse_ping_s: float = 15.0
    # How many Steps one worker process runs at once.
    worker_concurrency: int = Field(default=16, ge=1)
    # Finished root Runs (with their Steps and events) are deleted by the hourly prune Job once
    # they are this many days old.
    retention_days: int = Field(default=30, ge=1)
    # Outbound HTTP (the HTTP Node, polling Triggers). Off: localhost, private addresses and any
    # port are allowed. On: the strict policy, ports 80 and 443 only and no private addresses.
    http_strict_network: bool = False
    # Graceful shutdown (ticket 25): once the worker is told to stop it claims nothing more and
    # waits this many seconds for its running Steps. Those still running then are abandoned, and
    # their leases lapse so another worker recovers them.
    shutdown_grace_s: float = Field(default=25.0, gt=0)
    # Credential encryption keyring: "vN:<base64 32 bytes>,...". The first key encrypts, all keys
    # decrypt (infra/crypto.py). No default: an unset SECRET_KEYS fails startup, so the app can
    # never silently encrypt with the public development key (docs/local.md).
    secret_keys: str = ""
    # Email from an Email Node that names no `smtp` Credential: Brevo's HTTPS API when a key is set,
    # else the SMTP server below when `smtp_host` is set, else the log.
    brevo_api_key: SecretStr | None = None
    brevo_base_url: str = "https://api.brevo.com"
    # The default SMTP server (no Credential needed). Unset: none.
    smtp_host: str | None = None
    smtp_port: int = Field(default=1025, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_security: Literal["none", "starttls", "ssl"] = "none"
    # The sender of every Workflow email, whichever backend sends it (with Brevo, it must be a
    # sender verified there).
    email_from_address: str = "noreply@example.com"
    email_from_name: str = "AutoWorkflows"
    email_reply_to: str | None = None
    # Rows the prune Job deletes per transaction (spec: 1,000).
    prune_batch_size: int = Field(default=1000, ge=1)
    # Per-Workspace quotas (ADR-0018). Unset means no limit, which is the local default; the hosted
    # preview sets them in render.yaml so one signed-in person cannot exhaust the free plans.
    # Runs started per Workspace per hour (Child Runs are not counted). Over it, a start is refused
    # like a Workflow at its concurrency limit with on_limit "drop".
    quota_runs_per_hour: int | None = Field(default=None, ge=1)
    # Steps executed per Workspace per minute. Over it, a Step waits for its turn, as with an
    # outbound rate limit, so a busy Workspace slows down instead of failing.
    quota_steps_per_minute: int | None = Field(default=None, ge=1)
    # Workflows (not archived) and Credentials one Workspace may hold.
    quota_max_workflows: int | None = Field(default=None, ge=1)
    quota_max_credentials: int | None = Field(default=None, ge=1)
    # The shortest interval a cron or polling Trigger may be saved with, in seconds.
    quota_min_trigger_interval_s: int | None = Field(default=None, ge=1)

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, value: str) -> str:
        return normalize_database_url(value)

    @model_validator(mode="after")
    def _default_public_base_url(self) -> "Settings":
        if not self.public_base_url:
            self.public_base_url = f"http://localhost:{self.port}"
        return self

    @model_validator(mode="after")
    def _no_dev_keyring_when_hosted(self) -> "Settings":
        # The proxy secret is set only on a hosted instance, where the public development keyring
        # would leave every stored Credential readable by anyone who has this repository.
        if self.aw_proxy_secret is not None and DEV_SECRET_KEYS in self.secret_keys:
            raise ValueError(
                "SECRET_KEYS holds the public development key; set a new keyring when "
                "AW_PROXY_SECRET is set (docs/deploy.md)"
            )
        return self

    @model_validator(mode="after")
    def _access_needs_both_and_the_proxy_secret(self) -> "Settings":
        # Blank values count as unset, so an empty variable on a host does not half-enable it.
        self.aw_access_team_domain = (self.aw_access_team_domain or "").strip() or None
        self.aw_access_aud = (self.aw_access_aud or "").strip() or None
        if (self.aw_access_team_domain is None) != (self.aw_access_aud is None):
            raise ValueError("set both AW_ACCESS_TEAM_DOMAIN and AW_ACCESS_AUD, or neither")
        # Without the proxy secret, the Render address would take any request, and Access's
        # token would be the only thing between the internet and the app (docs/deploy.md).
        if self.access_enabled and self.aw_proxy_secret is None:
            raise ValueError(
                "AW_ACCESS_TEAM_DOMAIN and AW_ACCESS_AUD need AW_PROXY_SECRET (docs/deploy.md)"
            )
        return self

    @property
    def access_enabled(self) -> bool:
        """Per-user mode: each Cloudflare Access email has its own Workspace (ADR-0017)."""
        return self.aw_access_team_domain is not None and self.aw_access_aud is not None

    @property
    def allowed_hosts(self) -> frozenset[str]:
        """Host names the API and the SPA answer to (lower case, no port)."""
        extra = {h.strip().lower() for h in self.aw_allowed_hosts.split(",") if h.strip()}
        return LOCAL_HOSTS | extra

    @property
    def api_database_url(self) -> str:
        """URL for the request path: role aw_api, RLS enforced."""
        return _with_role(self.database_url, "aw_api", self.aw_api_db_password)

    @property
    def engine_database_url(self) -> str:
        """URL for the engine's queue and scheduler: role aw_engine, BYPASSRLS."""
        return _with_role(self.database_url, "aw_engine", self.aw_engine_db_password)


# Query parameters libpq (and so hosted providers' URLs) use that asyncpg does not accept.
_LIBPQ_ONLY_PARAMS = ("sslmode", "channel_binding")


def normalize_database_url(url: str) -> str:
    """The async SQLAlchemy form of a Postgres URL, as asyncpg accepts it.

    `postgres://` and `postgresql://` become `postgresql+asyncpg://`. libpq's `sslmode` becomes
    asyncpg's `ssl` (same values), and `channel_binding`, which asyncpg has no option for, is
    dropped. Any other URL is returned unchanged.
    """
    parsed = make_url(url)
    if parsed.drivername in ("postgres", "postgresql"):
        parsed = parsed.set(drivername="postgresql+asyncpg")
    if parsed.drivername != "postgresql+asyncpg":
        return url
    sslmode = parsed.query.get("sslmode")
    parsed = parsed.difference_update_query(_LIBPQ_ONLY_PARAMS)
    if isinstance(sslmode, str) and "ssl" not in parsed.query:
        parsed = parsed.update_query_dict({"ssl": sslmode})
    return _render(parsed)


def _render(url: URL) -> str:
    return url.render_as_string(hide_password=False)


def _with_role(url: str, username: str, password: str) -> str:
    return (
        make_url(url)
        .set(username=username, password=password)
        .render_as_string(hide_password=False)
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
