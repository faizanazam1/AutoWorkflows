"""Cancel racing child completions, many Runs at once (ticket 53, seam B).

Each parent Run waits on one Child Run of three chained Steps. Four workers drain concurrently while
the API cancels every other parent, so cancel transactions (parent Run lock, then the cancel_run
Jobs they enqueue) meet child completions (child Run lock, then parent Run lock). The lock order
says that never deadlocks; this test is where that would show.

The checks: every Run is terminal, no Job failed, no worker logged an error (a deadlock is logged
and the Step left to recovery), and each parent Sub-workflow Step is written once: it has at most
one terminal Attempt and at most one resume.
"""

import asyncio
import logging
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness, drain
from tests.harness.workflows import edge, graph, node, publish_workflow

pytestmark = pytest.mark.faults

WORKERS = 4
PARENTS = 12
CHILD_STEPS = ("a", "b", "c")
RUNS = "/api/v1/runs"
WORKFLOWS = "/api/v1/workflows"

CHILD = graph(
    [node(key, output=key) for key in CHILD_STEPS],
    [edge("ab", "a", "b"), edge("bc", "b", "c")],
)
_OPEN_WORK_SQL = text(
    """
    SELECT (SELECT count(*) FROM runs WHERE status IN ('queued', 'running'))
         + (SELECT count(*) FROM jobs WHERE status IN ('queued', 'running'))
    """
)


async def _drain_all(db: TestDatabase, workers: list[Any]) -> None:
    """Drain every worker concurrently until no Run or Job is left queued or running."""
    for _ in range(20):
        await asyncio.gather(*(drain(worker) for worker in workers))
        async with db.owner_engine.connect() as conn:
            if (await conn.execute(_OPEN_WORK_SQL)).scalar_one() == 0:
                return
    raise AssertionError("the Runs did not settle after 20 rounds of draining")


async def test_cancels_racing_child_completions_never_deadlock_and_write_each_step_once(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    caplog: pytest.LogCaptureFixture,
) -> None:
    ws = await workspace_factory.create()
    client: AsyncClient = await as_workspace(ws.id, "editor")
    child_id = await publish_workflow(client, CHILD, name="Child")
    parent_draft = graph([node("call", "subworkflow", workflow_id=child_id, input=None)])
    parent_id = await publish_workflow(client, parent_draft, name="Parent")
    run_ids: list[str] = []
    for _ in range(PARENTS):
        response = await client.post(f"{WORKFLOWS}/{parent_id}/runs", json={})
        assert response.status_code == 201, response.text
        run_ids.append(response.json()["id"])

    async def cancel_later(index: int, run_id: str) -> int:
        # Staggered, so cancels land between child Steps and not all before the workers start.
        await asyncio.sleep(0.005 * (index % 5))
        response = await client.post(f"{RUNS}/{run_id}/cancel")
        assert response.status_code in (200, 409), response.text
        return response.status_code

    workers = [engine_harness.new_worker(f"w{number}") for number in range(WORKERS)]
    with caplog.at_level(logging.ERROR, logger="autoworkflows"):
        cancels = [
            cancel_later(index, run_id) for index, run_id in enumerate(run_ids) if index % 2 == 0
        ]
        await asyncio.gather(_drain_all(db, workers), *cancels)
        await _drain_all(db, workers)

    errors = [record.getMessage() for record in caplog.records if record.levelno >= logging.ERROR]
    assert errors == []

    async with db.owner_engine.connect() as conn:
        open_runs = (
            await conn.execute(
                text("SELECT count(*) FROM runs WHERE status IN ('queued', 'running')")
            )
        ).scalar_one()
        failed_jobs = (
            await conn.execute(text("SELECT count(*) FROM jobs WHERE status = 'failed'"))
        ).scalar_one()
        parent_statuses = (
            await conn.execute(
                text("SELECT status, count(*) FROM runs WHERE workflow_id = :wf GROUP BY status"),
                {"wf": parent_id},
            )
        ).all()
        child_statuses = (
            await conn.execute(
                text("SELECT status, count(*) FROM runs WHERE workflow_id = :wf GROUP BY status"),
                {"wf": child_id},
            )
        ).all()
        # Terminal Attempts and resumes of each parent Sub-workflow Step.
        writes = (
            await conn.execute(
                text(
                    """
                    SELECT s.status, s.attempt,
                           count(a.id) FILTER (
                             WHERE a.outcome IN ('succeeded', 'failed', 'cancelled')
                           ) AS terminal_attempts
                    FROM step_runs s
                    JOIN runs r ON r.id = s.run_id
                    LEFT JOIN step_attempts a ON a.step_id = s.id
                    WHERE r.workflow_id = :wf
                    GROUP BY s.id, s.status, s.attempt
                    """
                ),
                {"wf": parent_id},
            )
        ).all()

    assert open_runs == 0
    assert failed_jobs == 0
    assert {status for status, _ in parent_statuses} <= {"cancelled", "succeeded"}
    assert {status for status, _ in child_statuses} <= {"cancelled", "succeeded"}
    assert len(writes) == PARENTS
    for step_status, attempt, terminal_attempts in writes:
        assert step_status in ("cancelled", "succeeded"), step_status
        assert attempt <= 2, f"a parent Step resumed {attempt} times"
        assert terminal_attempts <= 1, "a parent Step was written more than once"
