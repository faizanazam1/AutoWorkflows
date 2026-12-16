"""Who is making a request, and in which Workspace.

The app runs on one person's machine, so there are no accounts. Every request is the local owner
of the one hidden Workspace (ADR-0010 and the local-mode spec). The three dependency names stay
as the seam routes use. They all resolve to the same fixed context, so a route needs no identity
code. Tests that need another Workspace can use `app.dependency_overrides[get_request_context]`.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from autoworkflows.infra.audit import LOCAL_ACTOR
from autoworkflows.infra.tenancy import LOCAL_WORKSPACE_ID, ensure_local_workspace


@dataclass(frozen=True)
class RequestContext:
    workspace_id: uuid.UUID

    @property
    def actor(self) -> str:
        return LOCAL_ACTOR


async def get_request_context(request: Request) -> RequestContext:
    """The local owner. The first request of a process creates the Workspace if it is missing."""
    state = request.app.state
    if not getattr(state, "local_workspace_ready", False):
        await ensure_local_workspace(state.engine)
        state.local_workspace_ready = True
    return RequestContext(workspace_id=LOCAL_WORKSPACE_ID)


RequestContextDep = Annotated[RequestContext, Depends(get_request_context)]
# There are no roles: the three names are the same thing. Routes keep using the one they have.
EditorContextDep = RequestContextDep
OwnerContextDep = RequestContextDep
