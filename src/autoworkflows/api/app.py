"""Application factory for the HTTP API and the SPA."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.api.problems import install_problem_handlers
from autoworkflows.api.routes.health import router as health_router
from autoworkflows.api.spa import install_spa
from autoworkflows.infra.settings import Settings

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def create_app(
    settings: Settings,
    engine: AsyncEngine,
    lifespan: Lifespan | None = None,
) -> FastAPI:
    app = FastAPI(title="AutoWorkflows", lifespan=lifespan)
    app.state.engine = engine
    app.state.settings = settings
    install_problem_handlers(app)
    app.include_router(health_router, prefix="/api/v1")
    # Registered last: its catch-all GET must not shadow the API routes above.
    install_spa(app, settings.spa_dist_dir)
    return app
