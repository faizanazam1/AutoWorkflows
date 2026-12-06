"""Composition root: the only module that wires api and engine together.

Run with `uvicorn autoworkflows.main:app`.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from autoworkflows.api.app import create_app
from autoworkflows.infra.db import build_engine
from autoworkflows.infra.settings import get_settings


async def start_background_loops() -> None:
    # PLACEHOLDER: the worker and scheduler loops (spec: Architecture and process model)
    # will start here as background tasks in the same event loop. No-op for now.
    return None


settings = get_settings()
# Request path: role aw_api, RLS enforced. The engine loops will use settings.engine_database_url
# (role aw_engine, BYPASSRLS) for the queue and scheduler module only.
engine = build_engine(settings.api_database_url)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    if settings.aw_role in ("all", "worker"):
        await start_background_loops()
    try:
        yield
    finally:
        await engine.dispose()


if settings.aw_role in ("all", "api"):
    app = create_app(settings, engine, lifespan=lifespan)
else:
    # worker role: no HTTP routes, only the lifespan (background loops).
    app = FastAPI(title="AutoWorkflows worker", lifespan=lifespan)
