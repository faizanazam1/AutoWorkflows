"""Queue throughput (ticket 57): Steps per second, first claim to last completion.

RUNS Runs of a three-Step chain of trivial Steps (test.echo), spread over four Workspaces, drained
by worker processes running Worker.run_forever on the real clock (tests/load/worker_entry.py).
The cases vary the worker count, and add 200 idle Workspaces to show what the claim pays for
Workspaces it does not serve. Only sanity bounds are asserted; the numbers go to docs/design.md.

Run with `make load`.
"""

import time

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.engine.queue import claim_step
from autoworkflows.infra.db import build_engine
from tests.harness.auth import AsWorkspace
from tests.harness.database import TestDatabase
from tests.harness.workflows import edge, graph, node, publish_workflow
from tests.load.support import (
    create_workspaces,
    percentile,
    report,
    run_statuses,
    spawn_workers,
    step_window,
    stop_workers,
    wait_for_runs,
)

pytestmark = pytest.mark.load

RUNS = 500
WORKSPACES = 4
STEPS_PER_RUN = 3
CONCURRENCY = 4  # production WORKER_CONCURRENCY
CLAIMS = 200
CHAIN = graph(
    [node("a", "test.echo"), node("b", "test.echo"), node("c", "test.echo")],
    [edge("e1", "a", "b"), edge("e2", "b", "c")],
)


@pytest.mark.parametrize(
    ("workers", "idle"),
    [(1, 0), (2, 0), (4, 0), (4, 200)],
    ids=["1-worker", "2-workers", "4-workers", "4-workers-200-idle-workspaces"],
)
async def test_queue_throughput(
    load_db: TestDatabase,
    load_owner: AsyncEngine,
    load_as_workspace: AsWorkspace,
    workers: int,
    idle: int,
) -> None:
    busy = await create_workspaces(load_owner, WORKSPACES, prefix="Busy")
    for ws_id in busy:
        client = await load_as_workspace(ws_id, "editor")
        workflow_id = await publish_workflow(client, CHAIN, name="Chain")
        for _ in range(RUNS // WORKSPACES):
            response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
            assert response.status_code == 201, response.text
    if idle:
        await create_workspaces(load_owner, idle, prefix="Idle")

    processes = await spawn_workers(load_db, count=workers, concurrency=CONCURRENCY, tag="tp")
    try:
        await wait_for_runs(load_owner, busy, RUNS, processes)
    finally:
        codes = await stop_workers(processes)

    assert codes == [0] * workers, codes
    statuses = await run_statuses(load_owner, busy)
    window = await step_window(load_owner, busy)
    assert statuses == {"succeeded": RUNS}
    assert window.steps == RUNS * STEPS_PER_RUN
    steps_per_s = window.steps / window.span_s
    assert steps_per_s > 0

    report(
        f"throughput workers={workers} idle_workspaces={idle}",
        runs=RUNS,
        steps=window.steps,
        span_s=window.span_s,
        steps_per_s=steps_per_s,
        runs_per_s=RUNS / window.span_s,
    )


@pytest.mark.parametrize(
    "idle", [0, 200], ids=["claim-4-busy-workspaces", "claim-200-idle-workspaces"]
)
async def test_claim_latency_with_idle_workspaces(
    load_db: TestDatabase,
    load_owner: AsyncEngine,
    load_as_workspace: AsWorkspace,
    idle: int,
) -> None:
    """The claim alone, with queued Steps in four Workspaces. Each claim runs in a transaction that
    is rolled back, so the queue is the same for every sample. This isolates the claim's cost from
    the rest of a Step, which the throughput cases above mix in."""
    busy = await create_workspaces(load_owner, WORKSPACES, prefix="Claim")
    for ws_id in busy:
        client = await load_as_workspace(ws_id, "editor")
        workflow_id = await publish_workflow(client, CHAIN, name="Chain")
        for _ in range(8):
            response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
            assert response.status_code == 201, response.text
    if idle:
        await create_workspaces(load_owner, idle, prefix="Idle")

    engine = build_engine(load_db.engine_url)
    try:
        samples: list[float] = []
        for _ in range(CLAIMS):
            started = time.perf_counter()
            async with engine.connect() as conn:
                claimed = await claim_step(conn, "claim-bench")
                await conn.rollback()
            samples.append(time.perf_counter() - started)
            assert claimed is not None
    finally:
        await engine.dispose()

    report(
        f"claim latency idle_workspaces={idle}",
        claims=CLAIMS,
        p50_ms=1000 * percentile(samples, 50),
        p95_ms=1000 * percentile(samples, 95),
        mean_ms=1000 * sum(samples) / len(samples),
    )
