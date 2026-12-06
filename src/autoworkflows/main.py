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
from autoworkflows.engine.worker import Worker
from autoworkflows.infra.db import build_engine
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.memory import rss_watchdog
from autoworkflows.infra.settings import get_settings
from autoworkflows.nodes.registry import default_registry

settings = get_settings()
# Request path: role aw_api, RLS enforced. The worker below uses settings.engine_database_url
# (role aw_engine, BYPASSRLS), and only the engine package uses that role.
engine = build_engine(settings.api_database_url)
memory_log = logging.getLogger("autoworkflows.memory")
logger = logging.getLogger("autoworkflows")


async def _run_worker(stop: asyncio.Event) -> None:
    worker_engine = build_engine(settings.engine_database_url)
    expressions = Expressions()
    try:
        # http_policy is left at its default, STRICT_POLICY: no configuration reaches it.
        worker = Worker(
            worker_engine,
            default_registry,
            expressions,
            worker_id=f"worker-{new_id()}",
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
        await engine.dispose()


if settings.aw_role in ("all", "api"):
    app = create_app(settings, engine, lifespan=lifespan)
else:
    # worker role: no HTTP routes, only the lifespan (background loops).
    app = FastAPI(title="AutoWorkflows worker", lifespan=lifespan)
