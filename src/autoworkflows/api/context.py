"""Who is making a request, and in which Workspace.

Locally there are no accounts (ADR-0012): every request is the local owner of the one hidden
Workspace, and the actor is "local".

On the hosted preview with Cloudflare Access (ADR-0017, settings AW_ACCESS_TEAM_DOMAIN and
AW_ACCESS_AUD), `api/access.py` has already checked the request's Access token and put the
person's email in the request's state. The request belongs to that email's own Workspace, created
on its first request, and the email is the actor in audit rows and Approval decisions.

The three dependency names stay as the seam routes use. They all resolve the same way, so a route
needs no identity code. Tests that need another Workspace can use
`app.dependency_overrides[get_request_context]`.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request
from starlette.datastructures import State

from autoworkflows.api.access import EMAIL_STATE_KEY
from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.audit import LOCAL_ACTOR
from autoworkflows.infra.tenancy import (
    LOCAL_WORKSPACE_ID,
    ensure_email_workspace,
    ensure_local_workspace,
)


@dataclass(frozen=True)
class RequestContext:
    workspace_id: uuid.UUID
    actor: str = LOCAL_ACTOR


async def get_request_context(request: Request) -> RequestContext:
    state = request.app.state
    if state.settings.access_enabled:
        email = getattr(request.state, EMAIL_STATE_KEY, None)
        if not email:
            # The middleware refuses such requests first; this keeps a route that it skipped
            # from falling back to the local Workspace.
            raise ProblemError(401, "access_token_missing", "Sign in through Cloudflare Access")
        return RequestContext(workspace_id=await _email_workspace(state, email), actor=email)
    # The first request of a process creates the local Workspace if it is missing.
    if not getattr(state, "local_workspace_ready", False):
        await ensure_local_workspace(state.engine)
        state.local_workspace_ready = True
    return RequestContext(workspace_id=LOCAL_WORKSPACE_ID)


async def _email_workspace(state: State, email: str) -> uuid.UUID:
    """The email's Workspace, cached per process once it is known to exist."""
    cache: dict[str, uuid.UUID] = state.email_workspaces
    workspace_id = cache.get(email)
    if workspace_id is None:
        workspace_id = await ensure_email_workspace(state.engine, email)
        cache[email] = workspace_id
    return workspace_id


RequestContextDep = Annotated[RequestContext, Depends(get_request_context)]
# There are no roles: the three names are the same thing. Routes keep using the one they have.
EditorContextDep = RequestContextDep
OwnerContextDep = RequestContextDep
