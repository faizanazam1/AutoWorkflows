"""Run creation (engine-design.md "Run creation").

One transaction, on the caller's connection: the Run row, one Step row per Node, and a NOTIFY.
Root Steps (no incoming Edges) are queued at once; the rest wait for their upstream Steps. The
Graph is validated again here, against the Node catalog the caller passes in.

Admission (ticket 30, runs/admission.py): the Workflow row is locked FOR UPDATE. Queued Runs
ahead of this one take any free slot first. If the Workflow is still at its cap, `queue` inserts
this Run as a single `queued` row with no Steps, and `drop` raises ConcurrencyLimitReached and
creates nothing.
"""

import json
import math
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import insert, select, text
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.domain.validation import NodeCatalog, validate_graph
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.rate_limits import take_token
from autoworkflows.infra.schema import runs, workflow_versions
from autoworkflows.runs import quotas
from autoworkflows.runs.admission import (
    admit_queued,
    insert_steps,
    lock_workflow,
    pending_count,
    run_clock,
)
from autoworkflows.runs.events import append_events, run_status_event
from autoworkflows.runs.replay import ReplayInsert, ReplayRequest, build_replay

RunCreationCode = Literal["not_found", "workflow_archived", "not_published", "graph_invalid"]


class RunCreationError(Exception):
    """A Run cannot be created. The API layer maps `code` to a problem response."""

    def __init__(
        self,
        code: RunCreationCode,
        message: str,
        errors: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.errors = errors or []


@dataclass(frozen=True)
class ChildLink:
    """Where a Child Run sits under its parent Step (ticket 51). `deadline_cap` is the parent's
    deadline: the Child Run's own deadline is no later than it."""

    parent_run_id: uuid.UUID
    parent_step_id: uuid.UUID
    item_index: int
    depth: int
    deadline_cap: datetime | None
    # The Child's Lineage, derived from its parent's (runs/children.py child_lineage), so a Replay
    # of the parent gives it the same Idempotency-Keys as before.
    lineage_id: uuid.UUID


class ConcurrencyLimitReached(Exception):
    """The Workflow is at `max_concurrent_runs` and its `on_limit` is `drop` (ticket 30). The API
    maps it to 429 `code` (`concurrency_limit`). Nothing was created."""

    code = "concurrency_limit"
    title = "Concurrency limit reached"

    def __init__(self, *, limit: int, running: int) -> None:
        self.limit = limit
        self.running = running
        self.message = (
            f"The workflow already has {running} of {limit} Runs running, "
            "and it drops Runs over its concurrency limit"
        )
        super().__init__(self.message)


class RunQuotaReached(ConcurrencyLimitReached):
    """The Workspace has started its allowed Runs for the hour (ADR-0018). Nothing was created. It
    is a ConcurrencyLimitReached, so each caller refuses it as it refuses a dropped Run; the API
    maps it to 429 `run_quota`."""

    code = "run_quota"
    title = "Run quota reached"

    def __init__(self, *, limit: int, retry_after_s: float) -> None:
        super().__init__(limit=limit, running=limit)
        self.retry_after_s = retry_after_s
        minutes = max(1, math.ceil(retry_after_s / 60))
        self.message = (
            f"This workspace has started its {limit} Runs for the hour. "
            f"Try again in about {minutes} minute{'s' if minutes != 1 else ''}"
        )
        self.args = (self.message,)


async def _take_run_slot(conn: AsyncConnection, workspace_id: uuid.UUID) -> None:
    """Spend one Run from the Workspace's hourly quota (runs/quotas.py), or raise."""
    limit = quotas.current().runs_per_hour
    if limit is None:
        return
    wait = await take_token(
        conn, workspace_id, quotas.RUNS_BUCKET, capacity=limit, per_seconds=3600
    )
    if wait is not None:
        raise RunQuotaReached(limit=limit, retry_after_s=wait)


def _is_test_run(trigger_kind: str, replay: ReplayRequest | None) -> bool:
    """A Test Run, or a Replay of one, runs the hidden test Version (ticket 46)."""
    if trigger_kind == "test":
        return True
    return replay is not None and replay.source.trigger_kind == "test"


async def create_run(
    conn: AsyncConnection,
    *,
    workspace_id: uuid.UUID,
    workflow_id: uuid.UUID,
    trigger_kind: str,
    trigger_payload: dict[str, Any],
    catalog: NodeCatalog,
    idempotency_key: str | None = None,
    version_id: uuid.UUID | None = None,
    replay: ReplayRequest | None = None,
    rerun_of_run_id: uuid.UUID | None = None,
    child: ChildLink | None = None,
) -> uuid.UUID:
    """Create a Run of a Workflow Version and its Steps, or a queued Run. Returns the Run id.

    `replay` makes a Replay (ticket 28): the Run is on the source Run's Version, keeps its Lineage
    and copies the Steps that are not downstream of the replay point. Its payload is the caller's,
    which the route takes from the source Run. `rerun_of_run_id` marks a Re-run, which is on the
    current active Version (or `version_id`) and starts a new Lineage.

    The Workflow row is locked FOR UPDATE, so an archive cannot land between the check and the
    insert, and two creates cannot both take the last slot. Manual Runs do not check `enabled`:
    it pauses automatic Triggers only.

    Raises ConcurrencyLimitReached when the Workflow is at its cap and `on_limit` is `drop`, and
    RunQuotaReached (one of them) when the Workspace has used its hourly Run quota.
    """
    wf = await lock_workflow(conn, workflow_id)
    if wf is None:
        raise RunCreationError("not_found", "Workflow not found")
    if wf.archived_at is not None:
        raise RunCreationError("workflow_archived", "The workflow is archived")
    chosen = version_id if version_id is not None else wf.active_version_id
    if replay is not None:
        chosen = replay.source.workflow_version_id
    if chosen is None:
        raise RunCreationError("not_published", "Publish the workflow before running it")

    # A Test Run (ticket 46), and a Replay of one, run a hidden `kind=test` Version. Every other
    # Run runs a published Version, so a test Version can never be the active one.
    kind = "test" if _is_test_run(trigger_kind, replay) else "published"
    version = (
        await conn.execute(
            select(workflow_versions.c.id, workflow_versions.c.graph).where(
                workflow_versions.c.id == chosen,
                workflow_versions.c.workflow_id == workflow_id,
                workflow_versions.c.kind == kind,
            )
        )
    ).one_or_none()
    if version is None:
        raise RunCreationError("not_found", "Workflow version not found")

    size = len(json.dumps(version.graph, separators=(",", ":")).encode("utf-8"))
    graph, errors = validate_graph(version.graph, catalog, raw_size_bytes=size)
    if graph is None or errors:
        raise RunCreationError(
            "graph_invalid",
            "The workflow version is invalid",
            [error.to_dict() for error in errors],
        )

    # The Replay plan, from the source Run's Steps. Its replay points are stored on the Run, so
    # Admission can plan it again if the Run is queued.
    replay_insert: ReplayInsert | None = None
    stored_points: list[str] | None = None
    if replay is not None:
        replay_insert = await build_replay(
            conn,
            graph=graph,
            source_run_id=replay.source.id,
            points=replay.points,
        )
        stored_points = list(replay_insert.plan.points)

    # The Workspace's hourly Run quota (ADR-0018). Child Runs are bounded by the Steps quota
    # instead, so a Loop over a Sub-workflow does not spend the hour in one Run.
    if trigger_kind != "child":
        await _take_run_slot(conn, workspace_id)

    # Admission. Queued Runs of this Workflow that are ahead of this one take free slots first.
    running = await admit_queued(
        conn,
        workspace_id=workspace_id,
        workflow_id=workflow_id,
        max_concurrent_runs=wf.max_concurrent_runs,
        run_timeout_s=wf.run_timeout_s,
    )
    # Child Runs ignore the Body Workflow's cap (spec "Body Workflows"); they are never queued.
    limit = None if trigger_kind == "child" else wf.max_concurrent_runs
    at_limit = limit is not None and running >= limit
    if limit is not None and at_limit and wf.on_limit == "drop":
        raise ConcurrencyLimitReached(limit=limit, running=running)

    # The database owns the clock (ADR-0008). One statement gives both instants so they agree.
    clock = await run_clock(conn, wf.run_timeout_s, child.deadline_cap if child else None)
    run_id = new_id()
    common: dict[str, Any] = {
        "id": run_id,
        "workspace_id": workspace_id,
        "workflow_id": workflow_id,
        "workflow_version_id": version.id,
        "trigger_kind": trigger_kind,
        "trigger_payload": trigger_payload,
        "idempotency_key": idempotency_key,
        # A Replay keeps its source's Lineage (its Steps' idempotency keys stay the same); a Child
        # Run takes the Lineage its parent derived for it; any other Run starts its own.
        "lineage_id": (
            replay.source.lineage_id
            if replay is not None
            else (child.lineage_id if child is not None else run_id)
        ),
        "replay_of_run_id": replay.source.id if replay is not None else None,
        "rerun_of_run_id": rerun_of_run_id,
        "replay_points": stored_points,
        "parent_run_id": child.parent_run_id if child is not None else None,
        "parent_step_id": child.parent_step_id if child is not None else None,
        "item_index": child.item_index if child is not None else None,
        "depth": child.depth if child is not None else 0,
        "created_at": clock.now,
    }
    if at_limit:
        # queue: one row, no Steps, no start and no deadline until Admission.
        await conn.execute(
            insert(runs).values(**common, status="queued", pending_steps=0, deadline_at=None)
        )
        await append_events(conn, run_id, workspace_id, [run_status_event("queued")])
        return run_id

    pending = pending_count(graph, replay_insert)
    done = pending == 0
    await conn.execute(
        insert(runs).values(
            **common,
            status="succeeded" if done else "running",
            pending_steps=pending,
            deadline_at=clock.deadline,
            started_at=clock.now,
            finished_at=clock.now if done else None,
        )
    )
    step_events = await insert_steps(
        conn,
        run_id=run_id,
        workspace_id=workspace_id,
        graph=graph,
        now=clock.now,
        replay=replay_insert,
    )
    # The timeline starts with the Run, then each Step that is not pending, in the same
    # transaction. A Replay whose plan leaves nothing to run finishes here.
    events = [run_status_event("running"), *step_events]
    if done:
        events.append(run_status_event("succeeded"))
    await append_events(conn, run_id, workspace_id, events)
    await conn.execute(text("SELECT pg_notify('step_ready', '')"))
    return run_id
