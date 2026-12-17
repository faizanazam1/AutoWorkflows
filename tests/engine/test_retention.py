"""Retention, Guest Workspace cleanup and the hourly `prune` Job (ticket 31, spec "Data limits and
storage"). Retention is the `retention_days` setting (30 by default). Everything goes through the
HTTP API, the engine harness and the fake clock. The few database reads below only confirm what
the API cannot show (a deleted Workspace, a job row).
"""

from datetime import timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from autoworkflows.infra.settings import Settings
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
GUESTS = "/api/v1/auth/guest"


def _chain() -> dict[str, Any]:
    return graph([node("a"), node("b")], [edge("e", "a", "b")])


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _run_status(client: AsyncClient, run_id: str) -> int:
    response = await client.get(f"{RUNS}/{run_id}")
    return response.status_code


async def _scalar(db: TestDatabase, sql: str, **params: Any) -> Any:
    async with db.owner_engine.connect() as conn:
        return (await conn.execute(text(sql), params)).scalar_one()


async def _prune(harness: EngineHarness) -> None:
    """Enqueue this hour's prune Job and drain Jobs only. Steps are left alone, so a Run the test
    leaves in progress is still in progress when prune looks at it."""
    await harness.enqueue_scheduled_jobs()
    await harness.run_jobs_until_idle()


async def test_prune_deletes_finished_root_runs_older_than_thirty_days_by_default(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(client, _chain())

    old = await _start(client, workflow_id)
    await engine_harness.run_until_idle()
    db.advance_time(timedelta(days=29))
    recent = await _start(client, workflow_id)
    await engine_harness.run_until_idle()
    db.advance_time(timedelta(days=2))  # `old` is 31 days past its finish, `recent` 2 days

    await _prune(engine_harness)

    assert await _run_status(client, old) == 404
    assert await _run_status(client, recent) == 200


async def test_prune_keeps_runs_that_have_not_finished(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(client, _chain())

    unfinished = await _start(client, workflow_id)  # its Steps stay queued: never drained
    db.advance_time(timedelta(days=90))

    await _prune(engine_harness)

    assert await _run_status(client, unfinished) == 200


async def test_prune_deletes_a_run_with_its_steps_and_events(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(client, _chain())
    run_id = await _start(client, workflow_id)
    await engine_harness.run_until_idle()
    db.advance_time(timedelta(days=31))

    await _prune(engine_harness)

    # The cascade: no Step or run event of the Run is left behind.
    assert (await _scalar(db, "SELECT count(*) FROM step_runs WHERE run_id = :r", r=run_id)) == 0
    assert (await _scalar(db, "SELECT count(*) FROM run_events WHERE run_id = :r", r=run_id)) == 0


async def test_prune_deletes_in_batches_of_the_configured_size(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    settings: Settings,
) -> None:
    settings.prune_batch_size = 2  # five old Runs take three batches
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(client, _chain())
    run_ids = []
    for _ in range(5):
        run_ids.append(await _start(client, workflow_id))
        await engine_harness.run_until_idle()
    db.advance_time(timedelta(days=31))

    await _prune(engine_harness)

    assert [await _run_status(client, run_id) for run_id in run_ids] == [404] * 5


async def test_retention_follows_the_setting(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    settings: Settings,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(client, _chain())
    run_id = await _start(client, workflow_id)
    await engine_harness.run_until_idle()
    db.advance_time(timedelta(days=4))

    # The default is 30 days, so a four-day-old Run is kept.
    await _prune(engine_harness)
    assert await _run_status(client, run_id) == 200

    # A shorter retention takes effect on the next prune, with no restart.
    settings.retention_days = 3
    db.advance_time(timedelta(hours=1))  # the next hour's prune Job
    await _prune(engine_harness)
    assert await _run_status(client, run_id) == 404


async def test_a_longer_retention_keeps_older_runs(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    settings: Settings,
) -> None:
    settings.retention_days = 90
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(client, _chain())
    run_id = await _start(client, workflow_id)
    await engine_harness.run_until_idle()
    db.advance_time(timedelta(days=60))

    await _prune(engine_harness)

    assert await _run_status(client, run_id) == 200

    db.advance_time(timedelta(days=31))  # 91 days after its finish
    await _prune(engine_harness)

    assert await _run_status(client, run_id) == 404


async def test_a_guest_idle_for_a_day_is_cancelled_then_deleted_on_a_later_pass(
    db: TestDatabase,
    app_client: AsyncClient,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    guest = (await app_client.post(GUESTS)).json()
    guest_ws = guest["workspace"]["id"]
    client = await as_workspace(guest_ws, "owner")
    workflow_id = await publish_workflow(client, _chain())
    run_id = await _start(client, workflow_id)  # in progress: its Steps are never drained

    db.advance_time(timedelta(hours=23))
    await _prune(engine_harness)
    assert await _scalar(db, "SELECT status FROM runs WHERE id = :r", r=run_id) == "running"

    db.advance_time(timedelta(hours=2))  # 25 h idle: pass one cancels the Run
    await _prune(engine_harness)
    assert await _scalar(db, "SELECT status FROM runs WHERE id = :r", r=run_id) == "cancelled"
    assert await _scalar(db, "SELECT count(*) FROM workspaces WHERE id = :w", w=guest_ws) == 1

    db.advance_time(timedelta(hours=1))  # the next hour's pass deletes it
    await _prune(engine_harness)
    assert await _scalar(db, "SELECT count(*) FROM workspaces WHERE id = :w", w=guest_ws) == 0
    assert await _scalar(db, "SELECT count(*) FROM runs WHERE id = :r", r=run_id) == 0


async def test_a_guest_active_within_a_day_is_kept(
    db: TestDatabase,
    app_client: AsyncClient,
    engine_harness: EngineHarness,
) -> None:
    idle_ws = (await app_client.post(GUESTS)).json()["workspace"]["id"]
    db.advance_time(timedelta(hours=20))
    active_ws = (await app_client.post(GUESTS)).json()["workspace"]["id"]

    db.advance_time(timedelta(hours=5))  # idle_ws: 25 h. active_ws: 5 h.
    await _prune(engine_harness)

    assert await _scalar(db, "SELECT count(*) FROM workspaces WHERE id = :w", w=idle_ws) == 0
    assert await _scalar(db, "SELECT count(*) FROM workspaces WHERE id = :w", w=active_ws) == 1


async def test_the_hourly_prune_job_is_enqueued_once_per_hour(
    db: TestDatabase,
    engine_harness: EngineHarness,
) -> None:
    assert await engine_harness.enqueue_scheduled_jobs() is True
    assert await engine_harness.enqueue_scheduled_jobs() is False  # same hour: no second Job
    assert await engine_harness.enqueue_scheduled_jobs() is False
    assert await _scalar(db, "SELECT count(*) FROM jobs WHERE kind = 'prune'") == 1

    db.advance_time(timedelta(hours=1))
    assert await engine_harness.enqueue_scheduled_jobs() is True
    assert await _scalar(db, "SELECT count(*) FROM jobs WHERE kind = 'prune'") == 2


async def _seed_job(db: TestDatabase, *, status: str, age_days: int, future: bool = False) -> Any:
    """A Job row written straight to the table. Its clock is the fake clock. `future` makes a
    queued Job unavailable and a running Job's lease unexpired, so no worker claims it here."""
    async with db.owner_engine.begin() as conn:
        return (
            await conn.execute(
                text(
                    """
                    INSERT INTO jobs (id, kind, payload, status, available_at, lease_id,
                                      lease_expires_at, attempt, created_at, finished_at)
                    SELECT gen_random_uuid(), 'test_noop', '{}'::jsonb, :status,
                      CASE WHEN CAST(:future AS boolean)
                        THEN app_now() + make_interval(days => 1)
                        ELSE app_now() - make_interval(days => CAST(:age AS int)) END,
                      CASE WHEN :status = 'running' THEN gen_random_uuid() END,
                      CASE WHEN :status = 'running' AND CAST(:future AS boolean)
                        THEN app_now() + make_interval(days => 1) END,
                      1,
                      app_now() - make_interval(days => CAST(:age AS int)),
                      CASE WHEN :status IN ('succeeded', 'failed')
                        THEN app_now() - make_interval(days => CAST(:age AS int)) END
                    RETURNING id
                    """
                ),
                {"status": status, "age": age_days, "future": future},
            )
        ).scalar_one()


async def _surviving(db: TestDatabase, ids: list[Any]) -> set[Any]:
    async with db.owner_engine.connect() as conn:
        rows = await conn.execute(text("SELECT id FROM jobs WHERE id = ANY(:ids)"), {"ids": ids})
        return {row.id for row in rows}


async def test_prune_deletes_finished_jobs_older_than_seven_days_and_keeps_the_rest(
    db: TestDatabase,
    engine_harness: EngineHarness,
    settings: Settings,
) -> None:
    settings.prune_batch_size = 2  # three old finished Jobs take two batches
    old = [
        await _seed_job(db, status="succeeded", age_days=8),
        await _seed_job(db, status="failed", age_days=8),
        await _seed_job(db, status="succeeded", age_days=30),
    ]
    recent = [
        await _seed_job(db, status="succeeded", age_days=6),
        await _seed_job(db, status="failed", age_days=1),
    ]
    queued = await _seed_job(db, status="queued", age_days=30, future=True)
    running = await _seed_job(db, status="running", age_days=30, future=True)

    await _prune(engine_harness)

    assert await _surviving(db, old) == set()
    assert await _surviving(db, [*recent, queued, running]) == {*recent, queued, running}
