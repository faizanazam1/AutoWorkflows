"""Replay and Re-run, on the runs side (spec "Cancellation, Replay and Re-run"; ticket 28).

A Replay or a Re-run is a Run like any other: create_run (runs/creation.py) makes it, through
Admission and the quotas. This module loads the Run being replayed and its Steps, and turns the
plan of domain/replay.py into the Step rows that insert_steps writes.

Refusals raise ReplayRefused. Its `code` is the API problem code; the route maps it to a status.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.domain.graph import Graph
from autoworkflows.domain.replay import (
    OriginalStep,
    ReplayPlan,
    default_replay_points,
    plan_replay,
)
from autoworkflows.infra.schema import runs, step_runs

FINISHED_STATUSES = ("succeeded", "failed", "cancelled")


class ReplayRefused(Exception):
    """A Replay or Re-run cannot be made. Nothing was written."""

    def __init__(self, code: str, message: str, errors: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.errors = errors or []


@dataclass(frozen=True)
class SourceRun:
    """The Run being replayed or re-run, read before anything is written."""

    id: uuid.UUID
    workflow_id: uuid.UUID
    workflow_version_id: uuid.UUID
    status: str
    trigger_kind: str
    trigger_payload: dict[str, Any]
    lineage_id: uuid.UUID


@dataclass(frozen=True)
class ReplayRequest:
    """A Replay of `source`. `points` are the Node keys it starts from, or None for the default
    (every unhandled failure, upstream_failed and cancelled Step)."""

    source: SourceRun
    points: tuple[str, ...] | None = None


@dataclass(frozen=True)
class SourceStep:
    """A Step of the original Run, as a Replay copies it. `executed_step_id` is the Step whose
    Attempt produced the result: the Step itself, or the one it was copied from."""

    executed_step_id: uuid.UUID
    status: str
    output: Any
    emitted_port: str | None
    handled: bool | None
    error: Any
    edge_states: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ReplayInsert:
    plan: ReplayPlan
    source: dict[str, SourceStep]


async def load_source_run(conn: AsyncConnection, run_id: uuid.UUID, *, replay: bool) -> SourceRun:
    """Read the Run to replay or re-run. A Replay needs a failed or cancelled Run; a Re-run needs
    any finished Run. Any other Run is refused, so nothing is created for it."""
    row = (
        await conn.execute(
            select(
                runs.c.id,
                runs.c.workflow_id,
                runs.c.workflow_version_id,
                runs.c.status,
                runs.c.trigger_kind,
                runs.c.trigger_payload,
                runs.c.lineage_id,
            ).where(runs.c.id == run_id)
        )
    ).one_or_none()
    if row is None:
        raise ReplayRefused("not_found", "Run not found")
    if row.status not in FINISHED_STATUSES:
        raise ReplayRefused(
            "run_not_finished",
            "The run has not finished yet. Replay and re-run need a finished run.",
        )
    if replay and row.status == "succeeded":
        raise ReplayRefused(
            "run_not_replayable",
            "A succeeded run has nothing to replay. Re-run it instead.",
        )
    return SourceRun(
        id=row.id,
        workflow_id=row.workflow_id,
        workflow_version_id=row.workflow_version_id,
        status=row.status,
        trigger_kind=row.trigger_kind,
        trigger_payload=row.trigger_payload,
        lineage_id=row.lineage_id,
    )


async def build_replay(
    conn: AsyncConnection,
    *,
    graph: Graph,
    source_run_id: uuid.UUID,
    points: Sequence[str] | None,
) -> ReplayInsert:
    """Plan a Replay of the Run `source_run_id` on its (validated) Graph. `points` None means the
    default replay point set. Returns the plan, which holds the closed point set, and the
    original Steps it copies from."""
    rows = (
        await conn.execute(
            select(
                step_runs.c.id,
                step_runs.c.node_key,
                step_runs.c.status,
                step_runs.c.output,
                step_runs.c.emitted_port,
                step_runs.c.handled,
                step_runs.c.error,
                step_runs.c.edge_states,
                step_runs.c.reused_from_step_id,
            ).where(step_runs.c.run_id == source_run_id)
        )
    ).all()
    source = {
        row.node_key: SourceStep(
            executed_step_id=row.reused_from_step_id or row.id,
            status=row.status,
            output=row.output,
            emitted_port=row.emitted_port,
            handled=row.handled,
            error=row.error,
            edge_states=dict(row.edge_states or {}),
        )
        for row in rows
    }
    originals = {
        key: OriginalStep(status=step.status, handled=step.handled, edge_states=step.edge_states)
        for key, step in source.items()
    }

    if points is None:
        chosen: list[str] = default_replay_points(graph, originals)
        if not chosen:
            raise ReplayRefused("nothing_to_replay", "The run has no failed or cancelled step")
    else:
        known = {node.key for node in graph.nodes}
        unknown = [key for key in points if key not in known]
        if unknown:
            raise ReplayRefused(
                "unknown_node",
                "The replay starts from a node that is not in the workflow version",
                [
                    {
                        "node_key": key,
                        "path": "from_node_key",
                        "code": "unknown_node",
                        "message": f"No node {key!r} in this workflow version",
                    }
                    for key in unknown
                ],
            )
        chosen = list(points)
    return ReplayInsert(plan=plan_replay(graph, originals, chosen), source=source)


__all__ = [
    "ReplayInsert",
    "ReplayRefused",
    "ReplayRequest",
    "SourceRun",
    "SourceStep",
    "build_replay",
    "load_source_run",
]
