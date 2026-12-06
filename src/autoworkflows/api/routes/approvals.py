"""Approvals (ticket 50, spec "Durable waits": Approval; stories 42-43).

GET /api/v1/approvals?status=pending lists the approvals a person can decide: the newest first,
cursor-paginated, with the Workflow's name, the Run, the Step's key and the rendered message. Any
member may read it. The default status is pending; a pending approval counts only while its Step
is still waiting, so a timed-out or cancelled one drops off the list.

POST /api/v1/approvals/{approval_id}/decision records an approve or reject, with an optional
comment of at most 2000 characters, and resumes the Step on its `approved` or `rejected` port. Only
editors and owners may decide (EditorContextDep). A decision that is already made, or was timed
out, answers 409 approval_decided. One whose Step is no longer waiting (its Run was cancelled)
answers 409 approval_closed.
"""

import uuid
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import and_, select

from autoworkflows.api.context import EditorContextDep, RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.pagination import DEFAULT_LIMIT, CursorParam, LimitParam, page
from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.schema import approvals, step_runs, workflows
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.runs.approvals import (
    PENDING,
    ApprovalNotFound,
    ApprovalRefused,
    decide_approval,
)

router = APIRouter(tags=["approvals"])

ApprovalStatus = Literal["pending", "approved", "rejected", "timed_out"]
MAX_COMMENT_CHARS = 2000


class DecisionIn(BaseModel):
    decision: Literal["approve", "reject"]
    comment: str | None = Field(default=None, max_length=MAX_COMMENT_CHARS)


_COLUMNS = (
    approvals.c.id,
    approvals.c.run_id,
    approvals.c.step_id,
    approvals.c.node_key,
    approvals.c.workflow_id,
    workflows.c.name.label("workflow_name"),
    approvals.c.message,
    approvals.c.status,
    approvals.c.comment,
    approvals.c.decided_by,
    approvals.c.decided_at,
    approvals.c.created_at,
)


@router.get("/approvals")
async def list_approvals(
    ctx: RequestContextDep,
    engine: EngineDep,
    status: ApprovalStatus = "pending",
    cursor: CursorParam = None,
    limit: LimitParam = DEFAULT_LIMIT,
) -> dict[str, Any]:
    query = (
        select(*_COLUMNS)
        .select_from(
            approvals.join(
                workflows,
                and_(
                    workflows.c.id == approvals.c.workflow_id,
                    workflows.c.workspace_id == approvals.c.workspace_id,
                ),
            ).join(
                step_runs,
                and_(
                    step_runs.c.id == approvals.c.step_id,
                    step_runs.c.workspace_id == approvals.c.workspace_id,
                ),
            )
        )
        .where(approvals.c.status == status)
        .order_by(approvals.c.id.desc())
        .limit(limit + 1)
    )
    if status == PENDING:
        query = query.where(step_runs.c.status == "waiting")
    if cursor is not None:
        query = query.where(approvals.c.id < cursor)
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    return page(rows, limit, lambda row: row["id"])


@router.post("/approvals/{approval_id}/decision")
async def decide(
    approval_id: uuid.UUID,
    body: DecisionIn,
    ctx: EditorContextDep,
    engine: EngineDep,
) -> dict[str, Any]:
    """Approve or reject a pending approval. The Step resumes on the matching port in this
    request's transaction, and the decision is recorded as a Run event and in the audit log."""
    decision: Literal["approved", "rejected"] = (
        "approved" if body.decision == "approve" else "rejected"
    )
    try:
        async with tenant_transaction(engine, ctx.workspace_id) as conn:
            result = await decide_approval(
                conn,
                workspace_id=ctx.workspace_id,
                approval_id=approval_id,
                decision=decision,
                comment=body.comment,
                user_id=ctx.user_id,
                api_key_id=ctx.api_key_id,
            )
    except ApprovalNotFound as exc:
        raise ProblemError(404, "not_found", "Approval not found") from exc
    except ApprovalRefused as exc:
        raise ProblemError(409, exc.code, "The approval cannot be decided", exc.message) from exc
    return {
        "decision": result.decision,
        "comment": result.comment,
        "decided_by": result.decided_by,
        "decided_at": result.decided_at,
    }
