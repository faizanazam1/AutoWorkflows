"""Live Run streams over real HTTP (ticket 14, spec "SSE for a Run").

httpx's ASGI transport buffers a whole response, so these tests serve the app with uvicorn on a
loopback port. Requests carry the Workspace in a test header, read by a dependency override, and
every workflow is published and run through the API. The engine is driven with run_until_idle.
"""

import asyncio
import json
import socket
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request

from autoworkflows.api.app import create_app
from autoworkflows.api.context import RequestContext, get_request_context
from autoworkflows.api.problems import ProblemError
from autoworkflows.infra.settings import Settings
from autoworkflows.nodes.registry import NodeRegistry
from tests.harness.auth import WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKSPACE_HEADER = "X-Test-Workspace"
READ_TIMEOUT_S = 10.0
EXPECTED_EVENTS = 11  # run running, then queued/running/succeeded for a, b, c, then run succeeded


def make_app(db: TestDatabase, registry: NodeRegistry, tmp_path: Any, **overrides: Any) -> FastAPI:
    settings = Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db.owner_url,
        spa_dist_dir=tmp_path / "no-such-dist",
        **overrides,
    )
    app = create_app(settings, db.api_engine, node_registry=registry)

    async def _workspace_from_header(request: Request) -> RequestContext:
        raw = request.headers.get(WORKSPACE_HEADER)
        if raw is None:
            raise ProblemError(401, "unauthenticated", "Authentication required")
        return RequestContext(workspace_id=uuid.UUID(raw), role="owner")

    app.dependency_overrides[get_request_context] = _workspace_from_header
    return app


@asynccontextmanager
async def serving(app: FastAPI) -> AsyncIterator[str]:
    """Serve `app` on a free loopback port and yield its base URL."""
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port: int = probe.getsockname()[1]
    probe.close()
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            lifespan="off",
            log_level="warning",
            timeout_graceful_shutdown=1,
        )
    )
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:  # noqa: ASYNC110  # startup only; no test timing depends on it
            await asyncio.sleep(0.01)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task
        await app.state.run_stream_hub.aclose()


def client_for(base_url: str, workspace_id: uuid.UUID) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base_url,
        headers={WORKSPACE_HEADER: str(workspace_id), "X-Requested-With": "test"},
        timeout=READ_TIMEOUT_S,
    )


async def next_frame(lines: AsyncIterator[str]) -> dict[str, str] | None:
    """The next SSE frame as {field: value}, a comment as {"comment": text}, None at the end."""
    frame: dict[str, str] = {}
    async for line in lines:
        if line == "":
            if frame:
                return frame
            continue
        if line.startswith(":"):
            frame["comment"] = line[1:].strip()
            continue
        field, _, value = line.partition(":")
        frame[field] = value.removeprefix(" ")
    return frame or None


async def frame_within(lines: AsyncIterator[str]) -> dict[str, str] | None:
    return await asyncio.wait_for(next_frame(lines), READ_TIMEOUT_S)


async def read_until_end(lines: AsyncIterator[str]) -> list[dict[str, str]]:
    frames: list[dict[str, str]] = []
    while True:
        frame = await frame_within(lines)
        if frame is None:
            return frames
        frames.append(frame)
        if frame.get("event") == "end":
            return frames


def _id_sequence(frames: Sequence[dict[str, str] | None]) -> list[int]:
    return [int(f["id"]) for f in frames if f is not None and "id" in f]


async def _start(client: httpx.AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={"payload": {}})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


def _linear() -> dict[str, Any]:
    return graph(
        [node("a", output="A"), node("b", output="B"), node("c", output="C")],
        [edge("e_ab", "a", "b"), edge("e_bc", "b", "c")],
    )


async def _queued_run(client: httpx.AsyncClient) -> str:
    return await _start(client, await publish_workflow(client, _linear()))


async def test_finished_run_streams_every_event_then_end(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    node_registry: NodeRegistry,
    engine_harness: EngineHarness,
    tmp_path: Any,
) -> None:
    ws = await workspace_factory.create()
    async with (
        serving(make_app(db, node_registry, tmp_path)) as base,
        client_for(base, ws.id) as client,
    ):
        run_id = await _queued_run(client)
        await engine_harness.run_until_idle()

        async with client.stream("GET", f"/api/v1/runs/{run_id}/stream") as response:
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/event-stream")
            frames = await read_until_end(response.aiter_lines())

    assert _id_sequence(frames) == list(range(1, EXPECTED_EVENTS + 1))
    first = json.loads(frames[0]["data"])
    assert frames[0]["event"] == "run_status"
    assert first["data"] == {"status": "running"}
    assert frames[-1]["event"] == "end"
    assert json.loads(frames[-1]["data"]) == {"status": "succeeded"}


async def test_reconnect_resumes_after_last_event_id(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    node_registry: NodeRegistry,
    engine_harness: EngineHarness,
    tmp_path: Any,
) -> None:
    ws = await workspace_factory.create()
    async with (
        serving(make_app(db, node_registry, tmp_path)) as base,
        client_for(base, ws.id) as client,
    ):
        run_id = await _queued_run(client)
        await engine_harness.run_until_idle()

        async with client.stream(
            "GET", f"/api/v1/runs/{run_id}/stream", headers={"Last-Event-ID": "4"}
        ) as response:
            resumed = await read_until_end(response.aiter_lines())

        async with client.stream(
            "GET", f"/api/v1/runs/{run_id}/stream", params={"after": "9"}
        ) as response:
            tail = await read_until_end(response.aiter_lines())

    assert _id_sequence(resumed) == list(range(5, EXPECTED_EVENTS + 1))
    assert resumed[-1]["event"] == "end"
    assert _id_sequence(tail) == [10, 11]


async def test_live_run_streams_events_as_they_happen(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    node_registry: NodeRegistry,
    engine_harness: EngineHarness,
    tmp_path: Any,
) -> None:
    ws = await workspace_factory.create()
    async with (
        serving(make_app(db, node_registry, tmp_path)) as base,
        client_for(base, ws.id) as client,
    ):
        run_id = await _queued_run(client)
        async with client.stream("GET", f"/api/v1/runs/{run_id}/stream") as response:
            lines = response.aiter_lines()
            # The Run's first two events exist already: the stream sends them, then waits.
            before = [await frame_within(lines), await frame_within(lines)]
            assert [f["id"] for f in before if f] == ["1", "2"]

            await engine_harness.run_until_idle()

            rest = await read_until_end(lines)

    assert _id_sequence(rest) == list(range(3, EXPECTED_EVENTS + 1))
    assert rest[-1]["event"] == "end"


async def test_idle_stream_sends_pings(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    node_registry: NodeRegistry,
    tmp_path: Any,
) -> None:
    ws = await workspace_factory.create()
    app = make_app(db, node_registry, tmp_path, sse_ping_s=0.05)
    async with serving(app) as base, client_for(base, ws.id) as client:
        run_id = await _queued_run(client)
        async with client.stream("GET", f"/api/v1/runs/{run_id}/stream") as response:
            lines = response.aiter_lines()
            assert _id_sequence([await frame_within(lines), await frame_within(lines)]) == [
                1,
                2,
            ]
            ping = await frame_within(lines)

    assert ping is not None
    assert ping.get("comment") == "ping"


async def test_stream_closes_itself_after_max_stream_s(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    node_registry: NodeRegistry,
    tmp_path: Any,
) -> None:
    ws = await workspace_factory.create()
    app = make_app(db, node_registry, tmp_path, sse_max_stream_s=0.3)
    async with serving(app) as base, client_for(base, ws.id) as client:
        run_id = await _queued_run(client)
        async with client.stream("GET", f"/api/v1/runs/{run_id}/stream") as response:
            frames = await read_until_end(response.aiter_lines())

    # The Run is not finished, so the stream closes without an `end` event.
    assert _id_sequence(frames) == [1, 2]
    assert all(f.get("event") != "end" for f in frames)


async def test_a_workspace_has_five_stream_allowances(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    node_registry: NodeRegistry,
    tmp_path: Any,
) -> None:
    ws = await workspace_factory.create()
    other = await workspace_factory.create()
    app = make_app(db, node_registry, tmp_path)
    async with (
        serving(app) as base,
        client_for(base, ws.id) as client,
        client_for(base, other.id) as other_client,
    ):
        run_id = await _queued_run(client)
        other_run = await _queued_run(other_client)
        # Five open streams of this Workspace are represented by their allowances. Holding five
        # real connections open in one process is not reliable here (see the report), so the
        # allowances are taken directly and the HTTP answer is checked against them.
        hub = app.state.run_stream_hub
        slots = [hub.reserve(ws.id, 5) for _ in range(5)]
        assert all(slot is not None for slot in slots)

        refused = await client.get(f"/api/v1/runs/{run_id}/stream")
        assert refused.status_code == 429
        assert refused.json()["code"] == "too_many_streams"
        assert refused.headers["content-type"].startswith("application/problem+json")

        # Another Workspace has its own allowance.
        async with other_client.stream("GET", f"/api/v1/runs/{other_run}/stream") as other_response:
            assert other_response.status_code == 200

        for slot in slots:
            assert slot is not None
            slot.release()
        # With the allowances back, a stream is served again.
        async with client.stream("GET", f"/api/v1/runs/{run_id}/stream") as response:
            assert response.status_code == 200
            lines = response.aiter_lines()
            assert _id_sequence([await frame_within(lines), await frame_within(lines)]) == [
                1,
                2,
            ]


async def test_another_workspaces_run_is_not_found(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    node_registry: NodeRegistry,
    tmp_path: Any,
) -> None:
    owner = await workspace_factory.create()
    intruder = await workspace_factory.create()
    async with serving(make_app(db, node_registry, tmp_path)) as base:
        async with client_for(base, owner.id) as owner_client:
            run_id = await _queued_run(owner_client)
        async with client_for(base, intruder.id) as client:
            response = await client.get(f"/api/v1/runs/{run_id}/stream")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


@pytest.mark.parametrize("header", ["abc", "-1", "99999999999999999999"])
async def test_invalid_last_event_id_is_a_bad_request(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    node_registry: NodeRegistry,
    tmp_path: Any,
    header: str,
) -> None:
    ws = await workspace_factory.create()
    async with (
        serving(make_app(db, node_registry, tmp_path)) as base,
        client_for(base, ws.id) as client,
    ):
        run_id = await _queued_run(client)
        response = await client.get(
            f"/api/v1/runs/{run_id}/stream", headers={"Last-Event-ID": header}
        )
    assert response.status_code == 400
    assert response.json()["code"] == "invalid_last_event_id"
