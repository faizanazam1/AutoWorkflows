"""Error workflow (ticket 29, spec "Error workflow").

When a Root Run finishes `failed`, the same transaction starts one Run of the Workspace's error
workflow, with trigger_kind `error_workflow` and the idempotency key `error:{run_id}`. The engine
calls `fire_error_workflow` from complete_step, after the failed Run's own Workflow admission.

It does not fire for:
  - a Child Run (parent_run_id set; there are none yet, so this is a guard for later tickets),
  - a Run that is itself an Error workflow Run, or a Run of the error workflow,
  - a Run that is cancelled (the caller only calls it for `failed`).
If the error workflow is disabled, archived, or has no active version, nothing fires (logged).

A refusal by a quota or the Workflow's concurrency limit does not undo the failed Run: it is
recorded as a `log` event on the failed Run, and the finalize goes on. Refusals roll back only
the Error run's own attempt (a savepoint).

Lock order (engine-design.md "Lock order"): the failed Run's lock, then its own Workflow, then
the error Workflow, which is locked here. An Error workflow Run never fires, so nothing that
holds the error Workflow lock waits for another Workflow lock. The order is therefore acyclic.
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.domain.quotas import Quotas
from autoworkflows.domain.validation import NodeCatalog
from autoworkflows.infra.schema import runs, step_runs, workflow_versions, workflows, workspaces
from autoworkflows.infra.storage import SpaceGuard
from autoworkflows.runs.creation import (
    ConcurrencyLimitReached,
    RunCreationError,
    StorageFull,
    create_run,
)
from autoworkflows.runs.events import NewEvent
from autoworkflows.runs.quotas import QuotaExceeded

logger = logging.getLogger("autoworkflows.runs.error_workflow")

ERROR_WORKFLOW_TRIGGER = "error_workflow"


@dataclass(frozen=True)
class ErrorWorkflowContext:
    """What the engine passes to create a Run: the node catalog and quotas it validates and
    counts with, and the base URL for `run_url` in the payload."""

    catalog: NodeCatalog
    quotas: Quotas
    public_base_url: str
    space: SpaceGuard


async def fire_error_workflow(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    context: ErrorWorkflowContext,
) -> NewEvent | None:
    """Start the error workflow Run for the failed Root Run `run_id`, on the caller's transaction.

    The caller holds the failed Run's lock. Returns a `log` event for the failed Run when a quota
    or the concurrency limit refused the error Run. The caller appends it. None otherwise.
    """
    error_workflow_id = (
        await conn.execute(
            select(workspaces.c.error_workflow_id).where(workspaces.c.id == workspace_id)
        )
    ).scalar_one_or_none()
    if error_workflow_id is None:
        return None

    failed = (
        await conn.execute(
            select(
                runs.c.workflow_id,
                runs.c.workflow_version_id,
                runs.c.trigger_kind,
                runs.c.parent_run_id,
                runs.c.failure_reason,
                runs.c.finished_at,
            ).where(runs.c.id == run_id)
        )
    ).one()
    if (
        failed.parent_run_id is not None
        or failed.trigger_kind == ERROR_WORKFLOW_TRIGGER
        or failed.workflow_id == error_workflow_id
    ):
        return None

    # Lock the error Workflow (Run → own Workflow → error Workflow). create_run locks it again,
    # which is a no-op in this transaction.
    target = (
        await conn.execute(
            select(
                workflows.c.name,
                workflows.c.enabled,
                workflows.c.archived_at,
                workflows.c.active_version_id,
            )
            .where(workflows.c.id == error_workflow_id)
            # Same mode as admission's lock_workflow (see its docstring).
            .with_for_update(key_share=True)
        )
    ).one_or_none()
    if (
        target is None
        or not target.enabled
        or target.archived_at is not None
        or target.active_version_id is None
    ):
        logger.info("error workflow %s is not runnable; no Run for %s", error_workflow_id, run_id)
        # Visible on the failed Run, so a disabled or archived Error workflow is not a silent drop.
        return NewEvent(
            "log",
            {
                "level": "warning",
                "message": (
                    "The error workflow Run was not started: the error workflow is disabled,"
                    " archived or has no published version"
                ),
            },
        )

    payload = await _payload(conn, run_id=run_id, failed=failed, base_url=context.public_base_url)
    try:
        # A savepoint: a refusal raised by Python or by SQL undoes only the Error run's own rows.
        async with conn.begin_nested():
            await create_run(
                conn,
                workspace_id=workspace_id,
                workflow_id=error_workflow_id,
                trigger_kind=ERROR_WORKFLOW_TRIGGER,
                trigger_payload=payload,
                catalog=context.catalog,
                quotas=context.quotas,
                space=context.space,
                idempotency_key=f"error:{run_id}",
            )
    except QuotaExceeded as exc:
        logger.info("error workflow Run for %s refused by quota %s", run_id, exc.quota)
        return NewEvent(
            "log",
            {
                "level": "warning",
                "message": (
                    f"The error workflow Run was not started: quota {exc.quota} is exhausted"
                ),
                "quota": exc.quota,
            },
        )
    except StorageFull:
        logger.info("error workflow Run for %s refused: the database is full", run_id)
        return NewEvent(
            "log",
            {
                "level": "warning",
                "message": "The error workflow Run was not started: storage is full",
            },
        )
    except ConcurrencyLimitReached as exc:
        logger.info("error workflow Run for %s dropped at its concurrency limit", run_id)
        return NewEvent(
            "log",
            {"level": "warning", "message": f"The error workflow Run was not started: {exc}"},
        )
    except RunCreationError as exc:
        logger.info("error workflow Run for %s not created: %s", run_id, exc.code)
        return NewEvent(
            "log",
            {"level": "warning", "message": f"The error workflow Run was not started: {exc.code}"},
        )
    return None


async def _payload(
    conn: AsyncConnection,
    *,
    run_id: uuid.UUID,
    failed: Any,
    base_url: str,
) -> dict[str, Any]:
    """The spec payload: the failed Run, its Workflow and version, and its unhandled failures.
    A handled failure (routed through an `error` Edge) did not fail the Run, so it is not listed."""
    workflow_name = (
        await conn.execute(select(workflows.c.name).where(workflows.c.id == failed.workflow_id))
    ).scalar_one()
    version_no = (
        await conn.execute(
            select(workflow_versions.c.version_no).where(
                workflow_versions.c.id == failed.workflow_version_id
            )
        )
    ).scalar_one()
    step_rows = (
        await conn.execute(
            select(step_runs.c.node_key, step_runs.c.error)
            .where(
                step_runs.c.run_id == run_id,
                step_runs.c.status == "failed",
                step_runs.c.handled.is_not(True),
            )
            .order_by(step_runs.c.created_at, step_runs.c.node_key)
        )
    ).all()
    failed_steps = [
        {
            "key": row.node_key,
            "error_class": (row.error or {}).get("error_class"),
            "message": (row.error or {}).get("message"),
        }
        for row in step_rows
    ]
    return {
        "run_id": str(run_id),
        "workflow": {
            "id": str(failed.workflow_id),
            "name": workflow_name,
            "version": version_no,
        },
        "failure_reason": failed.failure_reason,
        "failed_steps": failed_steps,
        "run_url": f"{base_url.rstrip('/')}/runs/{run_id}",
        "finished_at": failed.finished_at.isoformat(),
    }
