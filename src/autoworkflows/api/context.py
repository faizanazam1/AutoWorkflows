"""Who is making a request, and in which Workspace.

`get_request_context` is the single authentication dependency every tenant route uses.
Ticket 06 implements session-cookie auth inside it, ticket 09 adds API keys. Until then it
rejects every request. Tests that need an authenticated caller before auth exists can use
`app.dependency_overrides[get_request_context]`.
"""

import uuid
from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import Depends

from autoworkflows.api.problems import ProblemError

Role = Literal["owner", "editor", "viewer"]


@dataclass(frozen=True)
class RequestContext:
    workspace_id: uuid.UUID
    role: Role
    user_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None

    @property
    def can_edit(self) -> bool:
        return self.role in ("owner", "editor")

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"


async def get_request_context() -> RequestContext:
    raise ProblemError(401, "unauthenticated", "Authentication required")


def require_editor(ctx: "RequestContextDep") -> RequestContext:
    if not ctx.can_edit:
        raise ProblemError(403, "forbidden", "This action needs the editor or owner role")
    return ctx


def require_owner(ctx: "RequestContextDep") -> RequestContext:
    if not ctx.is_owner:
        raise ProblemError(403, "forbidden", "This action needs the owner role")
    return ctx


RequestContextDep = Annotated[RequestContext, Depends(get_request_context)]
EditorContextDep = Annotated[RequestContext, Depends(require_editor)]
OwnerContextDep = Annotated[RequestContext, Depends(require_owner)]
