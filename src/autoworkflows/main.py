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
from autoworkflows.infra.crypto import Keyring, verify_canary
from autoworkflows.infra.db import build_engine
from autoworkflows.infra.email import build_email_sender
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.http import GuardedHttpClient
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.memory import rss_watchdog
from autoworkflows.infra.settings import get_settings
from autoworkflows.nodes.registry import default_registry

settings = get_settings()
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
    try:
        # Refuse to serve when the keys cannot decrypt the canary (spec user story 96). The error
        # propagates out of the lifespan, so the server does not start.
        await verify_canary(engine, keyring)
        if settings.aw_role in ("all", "worker"):
            loops = await start_background_loops(stop)
        yield
    finally:
        stop.set()
        for result in await asyncio.gather(*loops, return_exceptions=True):
            if isinstance(result, BaseException):
                logger.error("background loop stopped with an error", exc_info=result)
        watchdog.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await watchdog
        await email_client.aclose()
        await engine.dispose()


if settings.aw_role in ("all", "api"):
    app = create_app(
        settings, engine, lifespan=lifespan, keyring=keyring, email_sender=email_sender
    )
else:
    # worker role: no HTTP routes, only the lifespan (background loops).
    app = FastAPI(title="AutoWorkflows worker", lifespan=lifespan)
