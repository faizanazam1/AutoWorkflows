"""Cron Triggers (ticket 36): the API (validation, next_fire_at, edits) and the scheduler (fires,
misfires, concurrency, disabled Workflows, DST). Time moves with db.set_time; nothing sleeps.
Everything goes through HTTP and the in-process engine, like the webhook tests."""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from httpx import AsyncClient
from sqlalchemy import update

from autoworkflows.infra.schema import triggers
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
TRIGGERS = "/api/v1/triggers"
START = datetime(2026, 1, 1, tzinfo=UTC)


def _echo_graph() -> dict[str, Any]:
    return graph([node("e", "test.echo")])


async def _editor(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def _live_cron(
    editor: AsyncClient, config: dict[str, Any], name: str = "Scheduled"
) -> tuple[str, dict[str, Any]]:
    """A published, enabled Workflow with one cron Trigger. Returns (workflow_id, trigger)."""
    workflow_id = await publish_workflow(editor, _echo_graph(), name=name)
    enabled = await editor.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert enabled.status_code == 200, enabled.text
    created = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "cron", "config": config}
    )
    assert created.status_code == 201, created.text
    trigger: dict[str, Any] = created.json()
    return workflow_id, trigger


async def _cron_runs(editor: AsyncClient, workflow_id: str) -> list[dict[str, Any]]:
    response = await editor.get(f"{WORKFLOWS}/{workflow_id}/runs")
    assert response.status_code == 200, response.text
    runs: list[dict[str, Any]] = [
        run for run in response.json()["items"] if run["trigger_kind"] == "cron"
    ]
    return runs


async def _trigger(editor: AsyncClient, workflow_id: str) -> dict[str, Any]:
    response = await editor.get(f"{WORKFLOWS}/{workflow_id}/triggers")
    assert response.status_code == 200, response.text
    trigger: dict[str, Any] = response.json()["items"][0]
    return trigger


def _instant(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


async def _create_cron(editor: AsyncClient, workflow_id: str, config: dict[str, Any]) -> Any:
    return await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "cron", "config": config}
    )


# ---- the API --------------------------------------------------------------------------------


async def test_create_computes_next_fire_from_the_database_clock(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 7))
    _, trigger = await _live_cron(editor, {"expression": "*/15 * * * *"})

    assert trigger["kind"] == "cron"
    assert trigger["config"] == {"expression": "*/15 * * * *", "timezone": "UTC"}
    assert trigger["url"] is None
    assert _instant(trigger["next_fire_at"]) == _utc(2026, 1, 1, 0, 15)


async def test_create_stores_the_timezone_and_fires_in_local_time(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 0))
    _, trigger = await _live_cron(
        editor, {"expression": "0 9 * * *", "timezone": "America/New_York"}
    )
    # 09:00 in New York in January is 14:00 UTC.
    assert trigger["config"]["timezone"] == "America/New_York"
    assert _instant(trigger["next_fire_at"]) == _utc(2026, 1, 1, 14, 0)


async def test_a_webhook_trigger_has_no_next_fire(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(editor, _echo_graph())
    created = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
    )
    assert created.status_code == 201, created.text
    assert created.json()["next_fire_at"] is None


async def test_invalid_expression_is_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(editor, _echo_graph())
    response = await _create_cron(editor, workflow_id, {"expression": "61 * * * *"})
    assert response.status_code == 422, response.text
    body = response.json()
    assert body["code"] == "invalid_trigger_config"
    assert body["errors"][0]["code"] == "cron_invalid"
    assert body["errors"][0]["path"] == "config/expression"


async def test_an_interval_under_five_minutes_is_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(editor, _echo_graph())
    response = await _create_cron(editor, workflow_id, {"expression": "*/4 * * * *"})
    assert response.status_code == 422, response.text
    assert response.json()["errors"][0]["code"] == "cron_interval_too_short"


async def test_an_unknown_timezone_is_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(editor, _echo_graph())
    response = await _create_cron(
        editor, workflow_id, {"expression": "0 9 * * *", "timezone": "Mars/Olympus"}
    )
    assert response.status_code == 422, response.text
    error = response.json()["errors"][0]
    assert error["code"] == "timezone_invalid"
    assert error["path"] == "config/timezone"


async def test_unknown_config_fields_are_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(editor, _echo_graph())
    response = await _create_cron(editor, workflow_id, {"expression": "0 9 * * *", "seconds": "5"})
    assert response.status_code == 422, response.text


async def test_poll_triggers_are_available_and_validate_their_own_config(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    # A poll Trigger is accepted (ticket 54); an empty config is refused as a poll config.
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(editor, _echo_graph())
    response = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "poll", "config": {}}
    )
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "invalid_trigger_config"


async def test_a_refused_edit_changes_nothing(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 0))
    workflow_id, trigger = await _live_cron(editor, {"expression": "0 9 * * *"})
    before = _instant(trigger["next_fire_at"])

    response = await editor.patch(
        f"{TRIGGERS}/{trigger['id']}", json={"config": {"expression": "*/2 * * * *"}}
    )
    assert response.status_code == 422, response.text
    assert _instant((await _trigger(editor, workflow_id))["next_fire_at"]) == before


async def test_editing_the_expression_recomputes_next_fire_from_now(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 0))
    workflow_id, trigger = await _live_cron(editor, {"expression": "0 9 * * *"})
    assert _instant(trigger["next_fire_at"]) == _utc(2026, 1, 1, 9, 0)

    db.set_time(_utc(2026, 1, 1, 5, 0))
    response = await editor.patch(
        f"{TRIGGERS}/{trigger['id']}", json={"config": {"expression": "30 10 * * *"}}
    )
    assert response.status_code == 200, response.text
    assert response.json()["config"] == {"expression": "30 10 * * *", "timezone": "UTC"}
    assert _instant((await _trigger(editor, workflow_id))["next_fire_at"]) == _utc(
        2026, 1, 1, 10, 30
    )


async def test_editing_the_timezone_recomputes_next_fire(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 0))
    workflow_id, trigger = await _live_cron(editor, {"expression": "0 9 * * *"})
    assert _instant(trigger["next_fire_at"]) == _utc(2026, 1, 1, 9, 0)

    # 09:00 in Tokyo is 00:00 UTC, which is not after the clock, so the next one is tomorrow.
    response = await editor.patch(
        f"{TRIGGERS}/{trigger['id']}",
        json={"config": {"expression": "0 9 * * *", "timezone": "Asia/Tokyo"}},
    )
    assert response.status_code == 200, response.text
    assert _instant((await _trigger(editor, workflow_id))["next_fire_at"]) == _utc(2026, 1, 2, 0, 0)


async def test_an_unchanged_config_keeps_next_fire(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 0))
    workflow_id, trigger = await _live_cron(editor, {"expression": "0 9 * * *"})

    db.set_time(_utc(2026, 1, 1, 5, 0))
    response = await editor.patch(
        f"{TRIGGERS}/{trigger['id']}", json={"config": {"expression": "0 9 * * *"}}
    )
    assert response.status_code == 200, response.text
    assert _instant((await _trigger(editor, workflow_id))["next_fire_at"]) == _utc(2026, 1, 1, 9, 0)


async def test_rotating_a_cron_trigger_is_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    _, trigger = await _live_cron(editor, {"expression": "0 9 * * *"})
    response = await editor.post(f"{TRIGGERS}/{trigger['id']}/rotate")
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "not_a_webhook"


# ---- the scheduler ----------------------------------------------------------------------------


async def test_fires_at_the_scheduled_time_and_not_before(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 7))
    workflow_id, _ = await _live_cron(editor, {"expression": "*/15 * * * *"})

    db.set_time(_utc(2026, 1, 1, 0, 14, 59))
    await engine_harness.scheduler_tick()
    assert await _cron_runs(editor, workflow_id) == []

    db.set_time(_utc(2026, 1, 1, 0, 15))
    await engine_harness.scheduler_tick()
    runs = await _cron_runs(editor, workflow_id)
    assert len(runs) == 1
    run = (await editor.get(f"{RUNS}/{runs[0]['id']}")).json()
    assert run["trigger_payload"]["fire_time"] == "2026-01-01T00:15:00+00:00"
    await engine_harness.run_until_idle()
    assert (await editor.get(f"{RUNS}/{runs[0]['id']}")).json()["status"] == "succeeded"

    trigger = await _trigger(editor, workflow_id)
    assert _instant(trigger["next_fire_at"]) == _utc(2026, 1, 1, 0, 30)


async def test_two_concurrent_ticks_create_exactly_one_run(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 0))
    workflow_id, _ = await _live_cron(editor, {"expression": "*/15 * * * *"})

    db.set_time(_utc(2026, 1, 1, 0, 15))
    other = engine_harness.new_worker("other-loop")
    await asyncio.gather(
        engine_harness.scheduler_tick(),
        other.scheduler_tick(),
        engine_harness.scheduler_tick(),
        other.scheduler_tick(),
    )
    assert len(await _cron_runs(editor, workflow_id)) == 1


async def test_a_repeated_fire_for_the_same_instant_creates_no_second_run(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """If the stored next fire is put back over an instant that already fired, the key
    (trigger, fire time) refuses the second Run and the trigger still advances."""
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 0))
    workflow_id, trigger = await _live_cron(editor, {"expression": "*/15 * * * *"})

    db.set_time(_utc(2026, 1, 1, 0, 15))
    await engine_harness.scheduler_tick()
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            update(triggers)
            .where(triggers.c.id == trigger["id"])
            .values(next_fire_at=_utc(2026, 1, 1, 0, 15))
        )
    await engine_harness.scheduler_tick()

    assert len(await _cron_runs(editor, workflow_id)) == 1
    assert _instant((await _trigger(editor, workflow_id))["next_fire_at"]) == _utc(
        2026, 1, 1, 0, 30
    )


async def test_downtime_of_three_hours_on_a_fifteen_minute_cron_makes_one_run(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 0))
    workflow_id, _ = await _live_cron(editor, {"expression": "*/15 * * * *"})

    # Three hours of downtime: twelve fires were missed. Only the latest one, 03:00, is kept.
    db.set_time(_utc(2026, 1, 1, 3, 0))
    for _ in range(3):
        await engine_harness.scheduler_tick()

    runs = await _cron_runs(editor, workflow_id)
    assert len(runs) == 1
    run = (await editor.get(f"{RUNS}/{runs[0]['id']}")).json()
    assert run["trigger_payload"]["fire_time"] == "2026-01-01T03:00:00+00:00"
    assert _instant((await _trigger(editor, workflow_id))["next_fire_at"]) == _utc(
        2026, 1, 1, 3, 15
    )


async def test_a_daily_cron_missed_by_two_hours_is_skipped_and_logged(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    caplog: Any,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 0))
    workflow_id, _ = await _live_cron(editor, {"expression": "0 9 * * *"})

    db.set_time(_utc(2026, 1, 1, 11, 0))
    with caplog.at_level(logging.WARNING, logger="autoworkflows.triggers.cron"):
        await engine_harness.scheduler_tick()

    assert await _cron_runs(editor, workflow_id) == []
    assert any("missed its fire" in record.getMessage() for record in caplog.records)
    assert _instant((await _trigger(editor, workflow_id))["next_fire_at"]) == _utc(2026, 1, 2, 9, 0)


async def test_a_daily_cron_missed_by_thirty_minutes_fires_for_its_fire_time(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 0))
    workflow_id, _ = await _live_cron(editor, {"expression": "0 9 * * *"})

    db.set_time(_utc(2026, 1, 1, 9, 30))
    await engine_harness.scheduler_tick()
    runs = await _cron_runs(editor, workflow_id)
    assert len(runs) == 1
    run = (await editor.get(f"{RUNS}/{runs[0]['id']}")).json()
    assert run["trigger_payload"]["fire_time"] == "2026-01-01T09:00:00+00:00"


async def test_a_disabled_workflow_does_not_fire_but_the_trigger_advances(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 1, 1, 0, 0))
    workflow_id, _ = await _live_cron(editor, {"expression": "*/15 * * * *"})
    disabled = await editor.post(f"{WORKFLOWS}/{workflow_id}/disable")
    assert disabled.status_code == 200, disabled.text

    db.set_time(_utc(2026, 1, 1, 0, 15))
    await engine_harness.scheduler_tick()
    assert await _cron_runs(editor, workflow_id) == []
    assert _instant((await _trigger(editor, workflow_id))["next_fire_at"]) == _utc(
        2026, 1, 1, 0, 30
    )


async def test_dst_end_to_end_skips_the_gap_and_fires_once_on_the_next_day(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """New York, 02:30 daily. 8 Mar 2026 skips 02:30 (the clocks jump 02:00 to 03:00 EST to EDT),
    so the next fire is 9 Mar 02:30 EDT, which is 06:30 UTC."""
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(_utc(2026, 3, 7, 12, 0))
    workflow_id, trigger = await _live_cron(
        editor, {"expression": "30 2 * * *", "timezone": "America/New_York"}
    )
    assert _instant(trigger["next_fire_at"]) == _utc(2026, 3, 9, 6, 30)

    db.set_time(_utc(2026, 3, 8, 12, 0))
    await engine_harness.scheduler_tick()
    assert await _cron_runs(editor, workflow_id) == []

    db.set_time(_utc(2026, 3, 9, 6, 30))
    await engine_harness.scheduler_tick()
    runs = await _cron_runs(editor, workflow_id)
    assert len(runs) == 1
    run = (await editor.get(f"{RUNS}/{runs[0]['id']}")).json()
    assert run["trigger_payload"]["fire_time"] == "2026-03-09T06:30:00+00:00"
