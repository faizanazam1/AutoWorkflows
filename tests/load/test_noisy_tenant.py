"""Noisy tenant (ticket 57): a quiet Workspace's queue lag while another floods the queue.

A flood Workspace enqueues FLOOD_RUNS Runs of a two-Step chain, 1000 queued Steps, before any
worker starts. Then four worker processes start (production concurrency each), and a quiet
Workspace enqueues one Run every QUIET_INTERVAL_S until the flood has drained. The quiet
Workspace's queue lag (seconds from a Step's availability to its first Attempt) is recorded per
Step, with the flood's own lag and drain time for contrast.

The bounds are generous, as the ticket asks. A quiet Step is claimed on the claim after it becomes
available, or the one after that, because the claim serves the least recently claimed Workspace
first and a flood Workspace holds at most its cap of 3 running Steps. The time per claim and
Step is a few milliseconds here, so a Step should wait a handful of milliseconds to a few tens of
them. The bounds allow two orders of magnitude more than that.
"""

import asyncio
import contextlib

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.harness.auth import AsWorkspace
from tests.harness.database import TestDatabase
from tests.harness.workflows import edge, graph, node, publish_workflow
from tests.load.support import (
    create_workspaces,
    percentile,
    queue_lags,
    report,
    run_statuses,
    spawn_workers,
    step_window,
    stop_workers,
    wait_for_runs,
)

pytestmark = pytest.mark.load

FLOOD_RUNS = 500  # two Steps each: 1000 queued Steps
QUIET_INTERVAL_S = 0.1
QUIET_MIN_RUNS = 20
WORKERS = 4
CONCURRENCY = 4
QUIET_P95_BOUND_S = 2.0
QUIET_MAX_BOUND_S = 5.0
CHAIN = graph([node("a", "test.echo"), node("b", "test.echo")], [edge("e", "a", "b")])


async def _enqueue_quiet(
    client: AsyncClient, workflow_id: str, created: list[str], flood_done: asyncio.Event
) -> None:
    """Enqueue quiet Runs every QUIET_INTERVAL_S while the flood drains, and until at least
    QUIET_MIN_RUNS exist. The ids land in `created` as they are made."""
    while not (flood_done.is_set() and len(created) >= QUIET_MIN_RUNS):
        response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
        assert response.status_code == 201, response.text
        created.append(response.json()["id"])
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(flood_done.wait(), QUIET_INTERVAL_S)


async def test_a_quiet_workspace_keeps_a_bounded_lag_while_another_floods(
    load_db: TestDatabase,
    load_owner: AsyncEngine,
    load_as_workspace: AsWorkspace,
) -> None:
    flood_ws = (await create_workspaces(load_owner, 1, prefix="Flood"))[0]
    quiet_ws = (await create_workspaces(load_owner, 1, prefix="Quiet"))[0]
    flood = await load_as_workspace(flood_ws, "editor")
    quiet = await load_as_workspace(quiet_ws, "editor")
    flood_wf = await publish_workflow(flood, CHAIN, name="Flood")
    quiet_wf = await publish_workflow(quiet, CHAIN, name="Quiet")
    for _ in range(FLOOD_RUNS):
        response = await flood.post(f"/api/v1/workflows/{flood_wf}/runs", json={})
        assert response.status_code == 201, response.text

    processes = await spawn_workers(load_db, count=WORKERS, concurrency=CONCURRENCY, tag="nt")
    created: list[str] = []
    flood_done = asyncio.Event()
    producer = asyncio.create_task(_enqueue_quiet(quiet, quiet_wf, created, flood_done))
    try:
        await wait_for_runs(load_owner, [flood_ws], FLOOD_RUNS, processes)
        flood_done.set()
        await producer
        await wait_for_runs(load_owner, [quiet_ws], len(created), processes)
    finally:
        flood_done.set()
        if not producer.done():
            producer.cancel()
        codes = await stop_workers(processes)

    assert codes == [0] * WORKERS, codes
    assert await run_statuses(load_owner, [flood_ws]) == {"succeeded": FLOOD_RUNS}
    assert await run_statuses(load_owner, [quiet_ws]) == {"succeeded": len(created)}

    drain = await step_window(load_owner, [flood_ws])
    quiet_lags = await queue_lags(load_owner, [quiet_ws])
    flood_lags = await queue_lags(load_owner, [flood_ws])
    assert drain.steps == FLOOD_RUNS * 2
    assert len(quiet_lags) == len(created) * 2

    quiet_p95 = percentile(quiet_lags, 95)
    quiet_max = max(quiet_lags)
    report(
        "noisy tenant (1000 flood Steps, 4 workers x 4)",
        flood_drain_s=drain.span_s,
        flood_p50_lag_s=percentile(flood_lags, 50),
        flood_p95_lag_s=percentile(flood_lags, 95),
        flood_max_lag_s=max(flood_lags),
        quiet_runs=len(created),
        quiet_steps=len(quiet_lags),
        quiet_p50_lag_s=percentile(quiet_lags, 50),
        quiet_p95_lag_s=quiet_p95,
        quiet_max_lag_s=quiet_max,
    )
    assert quiet_p95 < QUIET_P95_BOUND_S
    assert quiet_max < QUIET_MAX_BOUND_S
    assert quiet_max < drain.span_s / 4, "the quiet lag is not much lower than the flood's drain"
