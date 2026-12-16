"""The Workflows overview: Trigger kinds, last Run, 7-day success rate and the dashboard stats."""

from datetime import timedelta
from typing import Any

from httpx import AsyncClient

from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import graph, node, publish_workflow

API = "/api/v1"
OVERVIEW = f"{API}/workflows/overview"


async def _overview(client: AsyncClient, **params: Any) -> dict[str, Any]:
    response = await client.get(OVERVIEW, params=params)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _run(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{API}/workflows/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


def _item(body: dict[str, Any], workflow_id: str) -> dict[str, Any]:
    (item,) = [item for item in body["items"] if item["id"] == workflow_id]
    return item


async def test_an_empty_app_has_no_workflows_and_zero_stats(app_client: AsyncClient) -> None:
    body = await _overview(app_client)

    assert body == {
        "items": [],
        "next_cursor": None,
        "stats": {"runs_today": 0, "failed_runs_today": 0, "pending_approvals": 0},
    }


async def test_a_workflow_with_no_runs_has_no_last_run_and_no_rate(
    app_client: AsyncClient,
) -> None:
    created = (await app_client.post(f"{API}/workflows", json={"name": "Fresh"})).json()

    item = _item(await _overview(app_client), created["id"])

    assert item["name"] == "Fresh"
    assert item["enabled"] is False
    assert item["published"] is False
    assert item["trigger_kinds"] == []
    assert item["last_run"] is None
    assert item["success_rate_7d"] is None
    assert item["runs_7d"] == 0


async def test_trigger_kinds_are_listed_once_each_and_sorted(app_client: AsyncClient) -> None:
    workflow_id = await publish_workflow(app_client, graph([node("a")]))
    for kind, config in (
        ("webhook", {}),
        ("webhook", {}),
        ("cron", {"expression": "0 9 * * *", "timezone": "UTC"}),
    ):
        response = await app_client.post(
            f"{API}/workflows/{workflow_id}/triggers", json={"kind": kind, "config": config}
        )
        assert response.status_code == 201, response.text

    item = _item(await _overview(app_client), workflow_id)

    assert item["trigger_kinds"] == ["cron", "webhook"]
    assert item["published"] is True


async def test_last_run_and_the_seven_day_success_rate(
    app_client: AsyncClient, engine_harness: EngineHarness, db: TestDatabase
) -> None:
    ok = await publish_workflow(app_client, graph([node("a")]), name="Good")
    mixed = await publish_workflow(app_client, graph([node("a", outcome="fail")]), name="Bad")
    await _run(app_client, mixed)
    await engine_harness.run_until_idle()
    for _ in range(3):
        await _run(app_client, ok)
    last_ok = await _run(app_client, ok)
    await engine_harness.run_until_idle()
    db.advance_time(timedelta(minutes=5))
    last_bad = await _run(app_client, mixed)
    await engine_harness.run_until_idle()

    body = await _overview(app_client)

    good = _item(body, ok)
    assert good["last_run"]["id"] == last_ok
    assert good["last_run"]["status"] == "succeeded"
    assert good["success_rate_7d"] == 1.0
    assert good["runs_7d"] == 4
    bad = _item(body, mixed)
    assert bad["last_run"]["id"] == last_bad
    assert bad["last_run"]["status"] == "failed"
    assert bad["success_rate_7d"] == 0.0
    assert bad["runs_7d"] == 2
    assert body["stats"]["runs_today"] == 6
    assert body["stats"]["failed_runs_today"] == 2


async def test_old_runs_leave_the_seven_day_window_but_stay_the_last_run(
    app_client: AsyncClient, engine_harness: EngineHarness, db: TestDatabase
) -> None:
    workflow_id = await publish_workflow(app_client, graph([node("a")]))
    await _run(app_client, workflow_id)
    await engine_harness.run_until_idle()
    db.advance_time(timedelta(days=8))

    body = await _overview(app_client)

    item = _item(body, workflow_id)
    assert item["last_run"]["status"] == "succeeded"
    assert item["success_rate_7d"] is None
    assert item["runs_7d"] == 0
    assert body["stats"]["runs_today"] == 0


async def test_test_runs_do_not_count(
    app_client: AsyncClient, engine_harness: EngineHarness
) -> None:
    workflow_id = await publish_workflow(app_client, graph([node("a", outcome="fail")]))
    started = await app_client.post(f"{API}/workflows/{workflow_id}/test-runs", json={})
    assert started.status_code == 201, started.text
    await engine_harness.run_until_idle()

    body = await _overview(app_client)

    assert _item(body, workflow_id)["last_run"] is None
    assert body["stats"] == {"runs_today": 0, "failed_runs_today": 0, "pending_approvals": 0}


async def test_pending_approvals_are_counted(
    app_client: AsyncClient, engine_harness: EngineHarness
) -> None:
    workflow_id = await publish_workflow(app_client, graph([node("gate", "approval")]))
    await _run(app_client, workflow_id)
    await engine_harness.run_until_idle()

    assert (await _overview(app_client))["stats"]["pending_approvals"] == 1

    approval_id = (await app_client.get(f"{API}/approvals")).json()["items"][0]["id"]
    await app_client.post(f"{API}/approvals/{approval_id}/decision", json={"decision": "approve"})
    await engine_harness.run_until_idle()
    assert (await _overview(app_client))["stats"]["pending_approvals"] == 0


async def test_archived_workflows_are_left_out_and_the_name_filter_works(
    app_client: AsyncClient,
) -> None:
    keep = (await app_client.post(f"{API}/workflows", json={"name": "Invoice sync"})).json()
    other = (await app_client.post(f"{API}/workflows", json={"name": "Nightly report"})).json()
    gone = (await app_client.post(f"{API}/workflows", json={"name": "Invoice old"})).json()
    assert (await app_client.delete(f"{API}/workflows/{gone['id']}")).status_code == 204

    everything = await _overview(app_client)
    filtered = await _overview(app_client, q="invoice")

    assert {item["id"] for item in everything["items"]} == {keep["id"], other["id"]}
    assert [item["id"] for item in filtered["items"]] == [keep["id"]]


async def test_the_overview_is_paged_newest_first(app_client: AsyncClient) -> None:
    ids = [
        (await app_client.post(f"{API}/workflows", json={"name": f"W{n}"})).json()["id"]
        for n in range(3)
    ]

    first = await _overview(app_client, limit=2)
    second = await _overview(app_client, limit=2, cursor=first["next_cursor"])

    assert [item["id"] for item in first["items"]] == [ids[2], ids[1]]
    assert [item["id"] for item in second["items"]] == [ids[0]]
    assert second["next_cursor"] is None
