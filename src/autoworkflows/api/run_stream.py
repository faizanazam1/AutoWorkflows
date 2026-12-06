"""Live Run streams for SSE (spec "Auth, API keys and API": "SSE for a Run").

One dedicated asyncpg connection per API process LISTENs on `run_events`, and its NOTIFY
payloads (Run ids) wake the subscribers of that Run. The connection is opened on the first
subscriber, not at startup, so it does not depend on the lifespan. A stream does not trust the
notification alone: it re-reads `seq > last sent` every time it wakes, and it wakes at least every
`sse_ping_s` seconds, so a lost notification costs at most one ping interval.

Each stream reads in tenant transactions (RLS). No database connection is held between reads.
"""

import asyncio
import json
import logging
import uuid
import weakref
from collections import defaultdict
from collections.abc import AsyncIterator, Mapping
from typing import Any, cast

import asyncpg  # pyright: ignore[reportMissingTypeStubs]
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.infra.schema import run_events, runs
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.runs.events import RUN_EVENTS_CHANNEL

logger = logging.getLogger("autoworkflows.api.run_stream")

# Events read per query while catching up. A full batch is followed at once by the next one.
READ_BATCH = 500
TERMINAL_STATUSES = frozenset({"succeeded", "failed", "cancelled"})

EVENT_COLUMNS = (
    run_events.c.seq,
    run_events.c.kind,
    run_events.c.step_id,
    run_events.c.node_key,
    run_events.c.attempt,
    run_events.c.data,
    run_events.c.created_at,
)


def public_event(row: Mapping[str, Any]) -> dict[str, Any]:
    """The event as the API shows it (timeline items and SSE data alike)."""
    return {
        "seq": row["seq"],
        "kind": row["kind"],
        "step_id": row["step_id"],
        "node_key": row["node_key"],
        "attempt": row["attempt"],
        "data": row["data"],
        "created_at": row["created_at"],
    }


def _listener_kwargs(url: URL) -> dict[str, Any]:
    """asyncpg connection arguments from the SQLAlchemy URL (no DSN string quoting)."""
    return {
        "host": url.host,
        "port": url.port,
        "user": url.username,
        "password": url.password,
        "database": url.database,
    }


class StreamSlot:
    """One of a Workspace's concurrent stream allowances. `release` is idempotent."""

    def __init__(self, hub: "RunStreamHub", workspace_id: uuid.UUID) -> None:
        self._hub = hub
        self._workspace_id = workspace_id
        self._released = False

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._hub._release(self._workspace_id)  # pyright: ignore[reportPrivateUsage]


class RunStreamHub:
    """Per-process fan-out of run_events notifications to the open streams of each Run."""

    def __init__(self, url: URL) -> None:
        self._url = url
        self._listener: Any = None
        self._listener_lock = asyncio.Lock()
        self._watchers: dict[uuid.UUID, set[asyncio.Event]] = defaultdict(set)
        self._open_streams: dict[uuid.UUID, int] = defaultdict(int)

    # ---- stream allowances -------------------------------------------------------------------

    def reserve(self, workspace_id: uuid.UUID, limit: int) -> StreamSlot | None:
        """Take one of the Workspace's stream allowances, or None when it has no room left.

        Synchronous, so two requests on the event loop cannot both take the last allowance.
        """
        if self._open_streams[workspace_id] >= limit:
            return None
        self._open_streams[workspace_id] += 1
        return StreamSlot(self, workspace_id)

    def _release(self, workspace_id: uuid.UUID) -> None:
        remaining = self._open_streams[workspace_id] - 1
        if remaining <= 0:
            self._open_streams.pop(workspace_id, None)
        else:
            self._open_streams[workspace_id] = remaining

    # ---- notification fan-out ----------------------------------------------------------------

    def watch(self, run_id: uuid.UUID) -> asyncio.Event:
        """Register a wake-up flag for a Run. It is set on every notification for that Run."""
        event = asyncio.Event()
        self._watchers[run_id].add(event)
        return event

    def unwatch(self, run_id: uuid.UUID, event: asyncio.Event) -> None:
        watchers = self._watchers.get(run_id)
        if watchers is None:
            return
        watchers.discard(event)
        if not watchers:
            self._watchers.pop(run_id, None)

    async def ensure_listening(self) -> None:
        """Open the LISTEN connection if it is not open, and reopen it if it dropped.

        After a reconnect every subscriber is woken, since notifications may have been missed.
        """
        if self._listener is not None and not self._listener.is_closed():
            return
        async with self._listener_lock:
            if self._listener is not None and not self._listener.is_closed():
                return
            listener = await asyncpg.connect(**_listener_kwargs(self._url))  # pyright: ignore[reportUnknownMemberType]
            await listener.add_listener(RUN_EVENTS_CHANNEL, self._on_notify)  # pyright: ignore[reportUnknownMemberType]
            self._listener = cast(Any, listener)
            for events in self._watchers.values():
                for event in events:
                    event.set()

    def _on_notify(self, _connection: object, _pid: int, _channel: str, payload: str) -> None:
        try:
            run_id = uuid.UUID(payload)
        except ValueError:
            return
        for event in self._watchers.get(run_id, ()):
            event.set()

    async def aclose(self) -> None:
        listener = self._listener
        self._listener = None
        if listener is not None and not listener.is_closed():
            await listener.close()


# ---- the stream -------------------------------------------------------------------------------


async def _run_status(
    engine: AsyncEngine, workspace_id: uuid.UUID, run_id: uuid.UUID
) -> str | None:
    async with tenant_transaction(engine, workspace_id) as conn:
        result = await conn.execute(select(runs.c.status).where(runs.c.id == run_id))
        return result.scalar_one_or_none()


async def _events_after(
    engine: AsyncEngine, workspace_id: uuid.UUID, run_id: uuid.UUID, after: int
) -> list[dict[str, Any]]:
    async with tenant_transaction(engine, workspace_id) as conn:
        rows = (
            (
                await conn.execute(
                    select(*EVENT_COLUMNS)
                    .where(run_events.c.run_id == run_id, run_events.c.seq > after)
                    .order_by(run_events.c.seq)
                    .limit(READ_BATCH)
                )
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def _frame(event: Mapping[str, Any]) -> str:
    """One SSE event: `id` is the per-Run seq, so Last-Event-ID resumes after it."""
    payload = json.dumps(jsonable_encoder(public_event(event)), separators=(",", ":"))
    return f"id: {event['seq']}\nevent: {event['kind']}\ndata: {payload}\n\n"


async def stream_run_events(
    *,
    engine: AsyncEngine,
    hub: RunStreamHub,
    slot: StreamSlot,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    after: int,
    ping_s: float,
    max_stream_s: float,
) -> AsyncIterator[str]:
    """The SSE body for one Run: every event after `after`, live, then `end` once the Run is
    terminal and every event has been sent. Ends early after `max_stream_s`, which the client
    resumes from its Last-Event-ID. The stream's allowance is released when the body ends.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max_stream_s
    next_ping = loop.time() + ping_s
    wake = hub.watch(run_id)
    last = after
    try:
        while True:
            # Clear before reading: a notification after this point is seen by the reads below
            # or wakes the wait, so none is lost.
            wake.clear()
            try:
                await hub.ensure_listening()
            except Exception:
                # The reads below still work. Only the latency of live updates is affected.
                logger.exception("run event listener is unavailable; polling until it returns")
            status = await _run_status(engine, workspace_id, run_id)
            if status is None:
                return  # the Run was deleted while streaming
            events = await _events_after(engine, workspace_id, run_id, last)
            for event in events:
                yield _frame(event)
                last = int(event["seq"])
            if events:
                next_ping = loop.time() + ping_s
            if len(events) == READ_BATCH:
                continue
            if status in TERMINAL_STATUSES:
                # The status was read before the events, and the Run's final event commits with
                # the status change, so every event of the Run has been sent by now.
                yield f"event: end\ndata: {json.dumps({'status': status})}\n\n"
                return
            now = loop.time()
            if now >= deadline:
                return
            try:
                await asyncio.wait_for(wake.wait(), timeout=min(next_ping, deadline) - now)
            except TimeoutError:
                now = loop.time()
                if now >= deadline:
                    return
                if now >= next_ping:
                    yield ": ping\n\n"
                    next_ping = now + ping_s
    finally:
        hub.unwatch(run_id, wake)
        slot.release()


def release_if_never_started(body: AsyncIterator[str], slot: StreamSlot) -> None:
    """A body that is never iterated (the client left first) never runs its `finally`, so its
    allowance is released when the body object is collected instead."""
    weakref.finalize(body, slot.release)
