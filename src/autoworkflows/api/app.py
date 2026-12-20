"""Application factory for the HTTP API and the SPA."""

import re
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.api.access import AccessIdentityMiddleware, AccessVerifier
from autoworkflows.api.csrf import CsrfHeaderMiddleware
from autoworkflows.api.host_guard import HostAllowlistMiddleware
from autoworkflows.api.problems import install_problem_handlers
from autoworkflows.api.proxy_gate import ProxySecretMiddleware
from autoworkflows.api.routes.approvals import router as approvals_router
from autoworkflows.api.routes.audit import router as audit_router
from autoworkflows.api.routes.credential_kinds import router as credential_kinds_router
from autoworkflows.api.routes.credentials import router as credentials_router
from autoworkflows.api.routes.dead_letter import router as dead_letter_router
from autoworkflows.api.routes.health import router as health_router
from autoworkflows.api.routes.hooks import router as hooks_router
from autoworkflows.api.routes.node_types import router as node_types_router
from autoworkflows.api.routes.run_events import router as run_events_router
from autoworkflows.api.routes.runs import router as runs_router
from autoworkflows.api.routes.starters import router as starters_router
from autoworkflows.api.routes.system import router as system_router
from autoworkflows.api.routes.test_runs import router as test_runs_router
from autoworkflows.api.routes.triggers import router as triggers_router
from autoworkflows.api.routes.workflow_overview import router as workflow_overview_router
from autoworkflows.api.routes.workflow_transfer import router as workflow_transfer_router
from autoworkflows.api.routes.workflow_versions import router as workflow_versions_router
from autoworkflows.api.routes.workflows import router as workflows_router
from autoworkflows.api.routes.workspace import router as workspace_router
from autoworkflows.api.run_stream import RunStreamHub
from autoworkflows.api.spa import install_spa
from autoworkflows.infra.crypto import Keyring
from autoworkflows.infra.email import ConsoleEmailSender, EmailSender
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.settings import Settings
from autoworkflows.nodes.registry import NodeRegistry, default_registry

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def _operation_id(route: APIRoute) -> str:
    """FastAPI's default operation id, but built from the lowest method name.

    The default takes the first element of a set of methods, and set order changes between
    processes (string hashing). A route with two methods, such as the webhook intake, would then
    get a different id on each export, so the committed frontend/openapi.json would drift.
    Single-method routes get the same ids as the default.
    """
    base = re.sub(r"\W", "_", f"{route.name}{route.path_format}")
    return f"{base}_{min(route.methods or {'get'}).lower()}"


def create_app(
    settings: Settings,
    engine: AsyncEngine,
    lifespan: Lifespan | None = None,
    email_sender: EmailSender | None = None,
    node_registry: NodeRegistry | None = None,
    expressions: Expressions | None = None,
    keyring: Keyring | None = None,
    access_verifier: AccessVerifier | None = None,
) -> FastAPI:
    # An Expressions pool passed in is the caller's to close. One created here is closed on
    # shutdown.
    owns_expressions = expressions is None
    pool: Expressions = expressions if expressions is not None else Expressions()

    @asynccontextmanager
    async def run_lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            if lifespan is None:
                yield
            else:
                async with lifespan(app):
                    yield
        finally:
            await app.state.run_stream_hub.aclose()
            if owns_expressions:
                pool.close()

    app = FastAPI(
        title="AutoWorkflows",
        lifespan=run_lifespan,
        generate_unique_id_function=_operation_id,
    )
    app.state.engine = engine
    app.state.settings = settings
    app.state.email_sender = email_sender or ConsoleEmailSender()
    app.state.node_registry = node_registry if node_registry is not None else default_registry
    app.state.expressions = pool
    # The keyring encrypts credentials. Parsed from settings when the caller passes none, so a
    # malformed SECRET_KEYS fails here, at startup.
    app.state.keyring = keyring if keyring is not None else Keyring.parse(settings.secret_keys)
    # Opens its LISTEN connection on the first live stream, so no startup step is needed.
    app.state.run_stream_hub = RunStreamHub(engine.url)
    install_problem_handlers(app)
    app.add_middleware(CsrfHeaderMiddleware)
    # Hosted preview with Cloudflare Access (ADR-0017): each request must carry a valid Access
    # token, and its email picks the Workspace (api/context.py). Runs after the proxy gate.
    # Tests pass a verifier whose certs endpoint is stubbed.
    app.state.email_workspaces = {}
    if settings.aw_access_team_domain is not None and settings.aw_access_aud is not None:
        verifier = access_verifier or AccessVerifier(
            settings.aw_access_team_domain, settings.aw_access_aud
        )
        app.add_middleware(AccessIdentityMiddleware, verifier=verifier)
    # Hosted preview only (ADR-0016): refuse requests that did not come through the Pages Function.
    if settings.aw_proxy_secret is not None:
        app.add_middleware(
            ProxySecretMiddleware, secret=settings.aw_proxy_secret.get_secret_value()
        )
    # Added last, so it runs first: an unknown Host is refused before anything else. No CORS
    # middleware is installed on purpose: the API answers no cross-origin request (the hosted
    # preview's Pages Function keeps the browser on one origin too).
    app.add_middleware(HostAllowlistMiddleware, allowed_hosts=settings.allowed_hosts)
    app.include_router(health_router, prefix="/api/v1")
    app.include_router(system_router, prefix="/api/v1")
    app.include_router(workspace_router, prefix="/api/v1")
    app.include_router(audit_router, prefix="/api/v1")
    # The fixed paths (/workflows/overview, /workflows/import) go before /workflows/{id}.
    app.include_router(workflow_overview_router, prefix="/api/v1")
    app.include_router(workflow_transfer_router, prefix="/api/v1")
    app.include_router(workflows_router, prefix="/api/v1")
    app.include_router(starters_router, prefix="/api/v1")
    app.include_router(node_types_router, prefix="/api/v1")
    app.include_router(workflow_versions_router, prefix="/api/v1")
    app.include_router(credential_kinds_router, prefix="/api/v1")
    app.include_router(credentials_router, prefix="/api/v1")
    app.include_router(runs_router, prefix="/api/v1")
    app.include_router(test_runs_router, prefix="/api/v1")
    app.include_router(dead_letter_router, prefix="/api/v1")
    app.include_router(run_events_router, prefix="/api/v1")
    app.include_router(triggers_router, prefix="/api/v1")
    app.include_router(approvals_router, prefix="/api/v1")
    # Webhook intake. Outside /api, so the CSRF header rule does not apply to it.
    app.include_router(hooks_router, prefix="/hooks")
    # Registered last: its catch-all GET must not shadow the API routes above.
    install_spa(app, settings.spa_dist_dir)
    return app
