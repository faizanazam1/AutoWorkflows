"""The Run timeline and its live stream (spec "Auth, API keys and API": "SSE for a Run").

The timeline is oldest first, unlike the other lists: `seq` is the cursor, and `after=<seq>` reads
the events that follow it. The stream sends the same events as SSE frames, with `id` set to the
seq, and resumes after `Last-Event-ID` when the client reconnects.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from autoworkflows.api.context import RequestContextDep
from autoworkflows.api.deps import EngineDep
from autoworkflows.api.problems import ProblemError
from autoworkflows.api.run_stream import (
    EVENT_COLUMNS,
    public_event,
    release_if_never_started,
    stream_run_events,
)
from autoworkflows.infra.schema import run_events, runs
from autoworkflows.infra.tenancy import tenant_transaction

router = APIRouter(tags=["runs"])

DEFAULT_EVENTS_LIMIT = 200
MAX_EVENTS_LIMIT = 500

MAX_SEQ = 2**63 - 1  # run_events.seq is a bigint
AfterParam = Annotated[int, Query(ge=0, le=MAX_SEQ, description="Events with seq above this")]
EventsLimitParam = Annotated[int, Query(ge=1, le=MAX_EVENTS_LIMIT)]


def _invalid_last_event_id() -> ProblemError:
    return ProblemError(
        400,
        "invalid_last_event_id",
        "Last-Event-ID must be a whole number",
    )


@router.get("/runs/{run_id}/events")
async def list_run_events(
    run_id: uuid.UUID,
    ctx: RequestContextDep,
    engine: EngineDep,
    after: AfterParam = 0,
    limit: EventsLimitParam = DEFAULT_EVENTS_LIMIT,
) -> dict[str, Any]:
    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        exists = (await conn.execute(select(runs.c.id).where(runs.c.id == run_id))).one_or_none()
        if exists is None:
            raise ProblemError(404, "not_found", "Run not found")
        rows = [
            dict(row)
            for row in (
                await conn.execute(
                    select(*EVENT_COLUMNS)
                    .where(run_events.c.run_id == run_id, run_events.c.seq > after)
                    .order_by(run_events.c.seq)
                    .limit(limit + 1)
                )
            )
            .mappings()
            .all()
        ]
    items = [public_event(row) for row in rows[:limit]]
    # More events follow when a row beyond the page exists. The cursor is the last seq returned.
    next_cursor = str(items[-1]["seq"]) if len(rows) > limit and items else None
    return {"items": items, "next_cursor": next_cursor}


@router.get("/runs/{run_id}/stream")
async def stream_run(
    run_id: uuid.UUID,
    request: Request,
    ctx: RequestContextDep,
    engine: EngineDep,
    after: Annotated[int | None, Query(ge=0, le=MAX_SEQ)] = None,
) -> StreamingResponse:
    """Server-Sent Events for one Run. Events after `Last-Event-ID` (or `after`, default 0) are
    sent first, then live ones, then `end` when the Run is terminal."""
    header = request.headers.get("last-event-id")
    start = after or 0
    if header is not None:
        if not (header.isascii() and header.isdigit()) or int(header) > MAX_SEQ:
            raise _invalid_last_event_id()
        start = int(header)

    async with tenant_transaction(engine, ctx.workspace_id) as conn:
        exists = (await conn.execute(select(runs.c.id).where(runs.c.id == run_id))).one_or_none()
    if exists is None:
        raise ProblemError(404, "not_found", "Run not found")

    state = request.app.state
    limit = state.settings.sse_max_streams_per_workspace
    slot = state.run_stream_hub.reserve(ctx.workspace_id, limit)
    if slot is None:
        raise ProblemError(
            429,
            "too_many_streams",
            "This Workspace has too many open Run streams",
            detail=f"At most {limit} streams are open at once.",
        )
    body = stream_run_events(
        engine=engine,
        hub=state.run_stream_hub,
        slot=slot,
        workspace_id=ctx.workspace_id,
        run_id=run_id,
        after=start,
        ping_s=state.settings.sse_ping_s,
        max_stream_s=state.settings.sse_max_stream_s,
    )
    release_if_never_started(body, slot)
    return StreamingResponse(
        body,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
