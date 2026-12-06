"""Application factory for the HTTP API and the SPA."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.api.csrf import CsrfHeaderMiddleware
from autoworkflows.api.problems import install_problem_handlers
from autoworkflows.api.routes.audit import router as audit_router
from autoworkflows.api.routes.auth import router as auth_router
from autoworkflows.api.routes.health import router as health_router
from autoworkflows.api.routes.workflows import router as workflows_router
from autoworkflows.api.routes.workspace import router as workspace_router
from autoworkflows.api.spa import install_spa
from autoworkflows.infra.email import ConsoleEmailSender, EmailSender
from autoworkflows.infra.settings import Settings
from autoworkflows.nodes.registry import NodeRegistry, default_registry

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def create_app(
    settings: Settings,
    engine: AsyncEngine,
    lifespan: Lifespan | None = None,
    email_sender: EmailSender | None = None,
    node_registry: NodeRegistry | None = None,
) -> FastAPI:
    app = FastAPI(title="AutoWorkflows", lifespan=lifespan)
    app.state.engine = engine
    app.state.settings = settings
    app.state.email_sender = email_sender or ConsoleEmailSender()
    app.state.node_registry = node_registry if node_registry is not None else default_registry
    install_problem_handlers(app)
    app.add_middleware(CsrfHeaderMiddleware)
    app.include_router(health_router, prefix="/api/v1")
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(workspace_router, prefix="/api/v1")
    app.include_router(audit_router, prefix="/api/v1")
    app.include_router(workflows_router, prefix="/api/v1")
    # Registered last: its catch-all GET must not shadow the API routes above.
    install_spa(app, settings.spa_dist_dir)
    return app
