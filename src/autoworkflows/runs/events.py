"""Run events: the append-only timeline of a Run and the SSE source (spec "Data limits and
storage", "SSE for a Run").

Every status change of a Run or a Step writes its event in the same transaction as the change.
Events are numbered per Run: `append_events` bumps `runs.event_seq` with an UPDATE, which takes
the Run row lock, so every event writer for one Run serializes on that lock. The sequence
numbers therefore follow commit order within the Run, which SSE resumption (`Last-Event-ID`)
relies on. Claiming a Step also takes the Run lock briefly for its `running` event. That lock is
per Run only, so claims of Steps in other Runs are unaffected.

`append_events` must run on a connection inside a transaction. It does not commit.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy import insert, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import run_events, runs

EventKind = Literal["run_status", "step_status", "log"]

# The channel the API process LISTENs on. The payload is the Run id as text.
RUN_EVENTS_CHANNEL = "run_events"


@dataclass(frozen=True)
class NewEvent:
    """One event to append. `data` holds the kind's payload; see the table comment in schema.py."""

    kind: EventKind
    data: dict[str, Any] = field(default_factory=dict)
    step_id: uuid.UUID | None = None
    node_key: str | None = None
    attempt: int | None = None


def run_status_event(status: str, failure_reason: str | None = None) -> NewEvent:
    data: dict[str, Any] = {"status": status}
    if failure_reason is not None:
        data["failure_reason"] = failure_reason
    return NewEvent("run_status", data)


def step_status_event(
    *,
    step_id: uuid.UUID,
    node_key: str,
    status: str,
    attempt: int | None = None,
    error_class: str | None = None,
    handled: bool | None = None,
) -> NewEvent:
    data: dict[str, Any] = {"status": status}
    if error_class is not None:
        data["error_class"] = error_class
    if handled is not None:
        data["handled"] = handled
    return NewEvent("step_status", data, step_id=step_id, node_key=node_key, attempt=attempt)


async def append_events(
    conn: AsyncConnection,
    run_id: uuid.UUID,
    workspace_id: uuid.UUID,
    events: Sequence[NewEvent],
) -> int:
    """Append `events` to the Run's timeline, in order, on the caller's transaction.

    Returns how many were appended. Notifies `run_events` with the Run id, delivered at commit.
    """
    if not events:
        return 0
    count = len(events)
    # The row lock is held until the caller's transaction ends, so the seq range below is
    # not handed to anyone else and commits in order.
    last = (
        await conn.execute(
            update(runs)
            .where(runs.c.id == run_id)
            .values(event_seq=runs.c.event_seq + count)
            .returning(runs.c.event_seq)
        )
    ).scalar_one()
    first = int(last) - count + 1
    rows = [
        {
            "id": new_id(),
            "workspace_id": workspace_id,
            "run_id": run_id,
            "seq": first + offset,
            "kind": event.kind,
            "step_id": event.step_id,
            "node_key": event.node_key,
            "attempt": event.attempt,
            "data": event.data,
        }
        for offset, event in enumerate(events)
    ]
    await conn.execute(insert(run_events), rows)
    await conn.execute(
        text(f"SELECT pg_notify('{RUN_EVENTS_CHANNEL}', :run_id)"),
        {"run_id": str(run_id)},
    )
    return count
