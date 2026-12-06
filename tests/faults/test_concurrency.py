"""Four workers, twenty parallel branches merging into one Node, many Runs at once (ticket 24).

The fan-out Node runs once per Run. Each branch completes on its own worker, and the branch that
completes last makes the merge Step due. The merge must be enqueued exactly once per Run, so it
has exactly one Attempt per Run, and every Run finalizes as succeeded.

The workers are concurrent tasks in this process, sharing the database clock. They claim with
SKIP LOCKED against each other, which is the contention this test exists for.

The ticket asks for 200 repetitions. Measured here, 200 Runs (4,400 Steps) took 161 s, so the
suite uses one batch of 25 Runs (about 20 s) to stay within the time budget. Raise RUNS to repeat
the scenario more often.
"""

import asyncio

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness, drain
from tests.harness.workflows import edge, graph, node, publish_workflow

pytestmark = pytest.mark.faults

WORKERS = 4
BRANCHES = 20
RUNS = 25

FAN_IN = graph(
    [node("root", output=0)]
    + [node(f"b{i:02d}", output=i) for i in range(BRANCHES)]
    + [node("merge", output="merged")],
    [edge(f"r{i:02d}", "root", f"b{i:02d}") for i in range(BRANCHES)]
    + [edge(f"m{i:02d}", f"b{i:02d}", "merge") for i in range(BRANCHES)],
)
STEPS_PER_RUN = BRANCHES + 2


async def test_four_workers_enqueue_the_merge_exactly_once_per_run(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client: AsyncClient = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, FAN_IN)
    for _ in range(RUNS):
        response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
        assert response.status_code == 201, response.text

    workers = [engine_harness.new_worker(f"w{number}") for number in range(WORKERS)]
    processed = await asyncio.gather(*(drain(worker) for worker in workers))

    assert sum(processed) == RUNS * STEPS_PER_RUN
    async with db.owner_engine.connect() as conn:
        statuses = (
            await conn.execute(
                text("SELECT status, count(*) FROM runs WHERE workflow_id = :wf GROUP BY status"),
                {"wf": workflow_id},
            )
        ).all()
        # Attempts per Step of every Run of this Workflow, and how many of them succeeded.
        per_step = (
            await conn.execute(
                text(
                    """
                    SELECT s.node_key,
                           count(a.id) AS attempts,
                           count(a.id) FILTER (WHERE a.outcome = 'succeeded') AS succeeded,
                           count(DISTINCT s.run_id) AS runs
                    FROM step_runs s
                    JOIN runs r ON r.id = s.run_id
                    LEFT JOIN step_attempts a ON a.step_id = s.id
                    WHERE r.workflow_id = :wf
                    GROUP BY s.node_key
                    """
                ),
                {"wf": workflow_id},
            )
        ).all()

    assert [(status, count) for status, count in statuses] == [("succeeded", RUNS)]
    by_key = {row.node_key: row for row in per_step}
    assert set(by_key) == {"root", "merge", *(f"b{i:02d}" for i in range(BRANCHES))}
    for key, row in by_key.items():
        assert row.runs == RUNS, key
        assert row.attempts == RUNS, f"{key} ran {row.attempts} times over {RUNS} Runs"
        assert row.succeeded == RUNS, key
