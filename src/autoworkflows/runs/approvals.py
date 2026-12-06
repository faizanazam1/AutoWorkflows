"""Approvals (ticket 50, spec "Durable waits": Approval; stories 42-43).

An Approval Step suspends with an approval request. The engine opens a `pending` row for it in the
Step's completion transaction (`open_approval`). A timeout closes it as `timed_out`
(`time_out_approval`). An editor's decision (`decide_approval`) closes it as `approved` or
`rejected` and resumes the Step in the same transaction. The decision is also a Run event and an
audit entry.

Lock order (engine-design.md "Lock order"): the Run row first, then the approval, then the Step.
Two decisions at once therefore serialize on the Run lock, and the second one finds the approval
no longer pending. A decision never takes the Workflow lock.

The Run and Step are read and written by the caller's connection, under its tenant transaction
(api) or the engine's (open and time out). Nothing here commits.
"""

import uuid
from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy import insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.audit import write_audit
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, approvals, runs, step_runs
from autoworkflows.runs.events import NewEvent, append_events, step_status_event

APPROVAL_TIMEOUT = "approval_timeout"
PENDING = "pending"
APPROVED = "approved"
REJECTED = "rejected"
TIMED_OUT = "timed_out"
DECISION_REASON = "decision"

Decision = Literal["approved", "rejected"]


class ApprovalNotFound(Exception):
    """No approval with that id in the caller's Workspace."""


class ApprovalRefused(Exception):
    """The approval cannot be decided. `code` is approval_decided (already decided or timed out)
    or approval_closed (its Step is no longer waiting, for example its Run was cancelled)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class DecisionResult:
    approval_id: uuid.UUID
    run_id: uuid.UUID
    step_id: uuid.UUID
    decision: Decision
    comment: str | None
    decided_by: uuid.UUID | None
    decided_at: str


async def open_approval(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    step_id: uuid.UUID,
    node_key: str,
    workflow_id: uuid.UUID,
    message: str | None,
) -> uuid.UUID:
    """Open the pending approval of a Step that is suspending. Returns its id."""
    approval_id = new_id()
    await conn.execute(
        insert(approvals).values(
            id=approval_id,
            workspace_id=workspace_id,
            run_id=run_id,
            step_id=step_id,
            node_key=node_key,
            workflow_id=workflow_id,
            message=message,
            status=PENDING,
            created_at=APP_NOW,
        )
    )
    return approval_id


async def time_out_approval(conn: AsyncConnection, *, step_id: uuid.UUID) -> None:
    """Close the pending approval of a Step whose timer fired. Other states are left alone."""
    await conn.execute(
        update(approvals)
        .where(approvals.c.step_id == step_id, approvals.c.status == PENDING)
        .values(status=TIMED_OUT, decided_at=APP_NOW)
    )


async def decide_approval(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    approval_id: uuid.UUID,
    decision: Decision,
    comment: str | None,
    user_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None,
) -> DecisionResult:
    """Decide a pending approval and resume its Step on the matching port. The caller's
    transaction is tenant-scoped, so another Workspace's approval reads as not found."""
    located = (
        await conn.execute(select(approvals.c.run_id).where(approvals.c.id == approval_id))
    ).one_or_none()
    if located is None:
        raise ApprovalNotFound
    run_id = located.run_id

    # Lock order: the Run, then the approval, then the Step.
    await conn.execute(select(runs.c.id).where(runs.c.id == run_id).with_for_update())
    current = (
        await conn.execute(
            select(
                approvals.c.status,
                approvals.c.step_id,
                approvals.c.node_key,
            )
            .where(approvals.c.id == approval_id)
            .with_for_update()
        )
    ).one()
    if current.status != PENDING:
        raise ApprovalRefused(
            "approval_decided", "This approval has already been decided or timed out"
        )
    step_id = current.step_id
    step_status = (
        await conn.execute(
            select(step_runs.c.status).where(step_runs.c.id == step_id).with_for_update()
        )
    ).scalar_one()
    if step_status != "waiting":
        raise ApprovalRefused(
            "approval_closed", "The Step is no longer waiting, so this approval cannot be decided"
        )

    decided = (
        await conn.execute(
            update(approvals)
            .where(approvals.c.id == approval_id)
            .values(
                status=decision,
                decided_by=user_id,
                comment=comment,
                decided_at=APP_NOW,
            )
            .returning(approvals.c.decided_at)
        )
    ).scalar_one()
    decided_at = decided.isoformat()
    payload: dict[str, Any] = {
        "decision": decision,
        "comment": comment,
        "decided_by": None if user_id is None else str(user_id),
        "decided_at": decided_at,
    }
    await conn.execute(
        update(step_runs)
        .where(step_runs.c.id == step_id)
        .values(
            status="queued",
            available_at=APP_NOW,
            resume={"reason": DECISION_REASON, "payload": payload},
            updated_at=APP_NOW,
        )
    )

    approver = str(user_id) if user_id is not None else f"api_key:{api_key_id}"
    await append_events(
        conn,
        run_id,
        workspace_id,
        [
            step_status_event(step_id=step_id, node_key=current.node_key, status="queued"),
            NewEvent(
                "log",
                {
                    "level": "info",
                    "message": f"Approval {decision} by {approver}",
                    "decision": decision,
                    "approver": approver,
                    "comment": comment,
                },
                step_id=step_id,
                node_key=current.node_key,
            ),
        ],
    )
    await write_audit(
        conn,
        workspace_id=workspace_id,
        actor_user_id=user_id,
        actor_api_key_id=api_key_id,
        action="approval.decided",
        target_type="approval",
        target_id=str(approval_id),
        diff={
            "status": {"from": PENDING, "to": decision},
            "comment": comment,
            "node_key": current.node_key,
            "run_id": str(run_id),
        },
    )
    await conn.execute(text("SELECT pg_notify('step_ready', '')"))
    return DecisionResult(
        approval_id=approval_id,
        run_id=run_id,
        step_id=step_id,
        decision=decision,
        comment=comment,
        decided_by=user_id,
        decided_at=decided_at,
    )
