"""Composition root: the only module that wires api and engine together.

Run with `uvicorn autoworkflows.main:app`.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from autoworkflows.api.app import create_app
from autoworkflows.engine.email import EmailService
from autoworkflows.engine.worker import Worker
from autoworkflows.infra import metrics
from autoworkflows.infra.crypto import Keyring, verify_canary
from autoworkflows.infra.db import build_engine
from autoworkflows.infra.email import build_email_sender
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import GuardedHttpClient
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.logging_setup import configure_logging
from autoworkflows.infra.memory import rss_watchdog
from autoworkflows.infra.settings import get_settings
from autoworkflows.infra.shutdown import stop_on_signals
from autoworkflows.infra.telemetry import Telemetry, build_telemetry
from autoworkflows.infra.tenancy import ensure_local_workspace
from autoworkflows.nodes.registry import default_registry

settings = get_settings()
# JSON logs on stdout (spec "Observability"). Pytest's caplog handler is not touched by this.
configure_logging(settings.log_level)
# OTLP exporters only when an OTEL_* endpoint is set (infra/telemetry.py). Otherwise both are None.
telemetry: Telemetry = build_telemetry()
metrics.install(telemetry.meter_provider)
# Request path: role aw_api, RLS enforced. The worker below uses settings.engine_database_url
# (role aw_engine, BYPASSRLS), and only the engine package uses that role. Executors that read
# credentials use the aw_api engine too (ADR-0005).
engine = build_engine(settings.api_database_url)
# Parsed at import: a malformed SECRET_KEYS stops the process before it serves.
keyring = Keyring.parse(settings.secret_keys)
# One SSRF-guarded client for the email provider (Brevo), shared by the API and the worker. Brevo
# is public, so the production policy reaches it; without a key the console backend is used.
email_client = GuardedHttpClient()
email_sender = build_email_sender(settings, email_client)
email_service = EmailService(
    sender=email_sender,
    workspace_per_day=settings.quotas().emails_per_day,
    budget=settings.email_budget(),
    reply_to=settings.email_reply_to,
)
memory_log = logging.getLogger("autoworkflows.memory")
logger = logging.getLogger("autoworkflows")
# Seconds past the worker's shutdown grace period that lifespan shutdown waits for the loops.
SHUTDOWN_MARGIN_S = 5.0


async def _run_worker(stop: asyncio.Event) -> None:
    worker_engine = build_engine(settings.engine_database_url)
    expressions = Expressions()
    try:
        # http_policy is left at its default, STRICT_POLICY: no configuration reaches it.
        worker = Worker(
            worker_engine,
            engine,
            default_registry,
            expressions,
            keyring,
            worker_id=f"worker-{new_id()}",
            email=email_service,
            quotas=settings.quotas(),
            public_base_url=settings.public_base_url,
            settings=settings,
            tracer_provider=telemetry.tracer_provider,
        )
        try:
            await worker.run_forever(stop)
        finally:
            await worker.aclose()
    finally:
        expressions.close()
        await worker_engine.dispose()


async def start_background_loops(stop: asyncio.Event) -> list[asyncio.Task[None]]:
    """Start the engine loops in this event loop. Each runs until `stop` is set.

    The scheduler loop joins here in a later ticket.
    """
    return [asyncio.create_task(_run_worker(stop), name="engine-worker")]


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    watchdog = asyncio.create_task(
        rss_watchdog(
            threshold_bytes=settings.rss_warn_mb * 1024 * 1024,
            interval_s=settings.rss_check_interval_s,
            log=memory_log,
        ),
        name="rss-watchdog",
    )
    stop = asyncio.Event()
    loops: list[asyncio.Task[None]] = []
    # SIGTERM stops claiming at once, before uvicorn drains its HTTP connections (infra/shutdown).
    signals = contextlib.ExitStack()
    signals.enter_context(stop_on_signals(stop))
    try:
        # Refuse to serve when the keys cannot decrypt the canary (spec user story 96). The error
        # propagates out of the lifespan, so the server does not start.
        await verify_canary(engine, keyring)
        # A fresh database gets its one hidden local Workspace here, before the first request.
        await ensure_local_workspace(engine)
        if settings.aw_role in ("all", "worker"):
            loops = await start_background_loops(stop)
        yield
    finally:
        # Shutdown (SIGTERM under uvicorn): the worker stops claiming and waits up to its grace
        # period for running Steps, then abandons them (ticket 25). The margin is for its own
        # cleanup after that; past it the loops are cancelled.
        stop.set()
        try:
            results = await asyncio.wait_for(
                asyncio.gather(*loops, return_exceptions=True),
                timeout=settings.shutdown_grace_s + SHUTDOWN_MARGIN_S,
            )
        except TimeoutError:
            logger.error("background loops did not stop within the shutdown deadline")
        else:
            for result in results:
                if isinstance(result, BaseException):
                    logger.error("background loop stopped with an error", exc_info=result)
        signals.close()
        watchdog.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watchdog
        await email_client.aclose()
        await engine.dispose()
        telemetry.shutdown()


if settings.aw_role in ("all", "api"):
    app = create_app(
        settings, engine, lifespan=lifespan, keyring=keyring, email_sender=email_sender
    )
else:
    # worker role: no HTTP routes, only the lifespan (background loops).
    app = FastAPI(title="AutoWorkflows worker", lifespan=lifespan)
