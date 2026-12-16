"""Starter workflows: the gallery list, and creating a Workflow from a starter."""

from datetime import timedelta

from httpx import AsyncClient

from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness

API = "/api/v1"
STARTERS = f"{API}/starters"


async def test_the_gallery_lists_the_sample_workflows(app_client: AsyncClient) -> None:
    response = await app_client.get(STARTERS)

    assert response.status_code == 200, response.text
    by_key = {item["key"]: item for item in response.json()}
    assert set(by_key) == {"hello", "router", "steady", "parent"}
    assert by_key["hello"]["name"] == "Hello, world"
    assert all(item["description"] for item in by_key.values())
    assert by_key["router"]["node_count"] == 4
    assert by_key["parent"]["requires"] == ["Hello, world"]
    assert by_key["hello"]["requires"] == []


async def test_creating_from_a_starter_makes_a_new_unpublished_workflow(
    app_client: AsyncClient,
) -> None:
    response = await app_client.post(f"{STARTERS}/router/workflows")

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["name"] == "Order router"
    assert created["draft_issues"] == []
    assert created["active_version_id"] is None
    assert created["also_created"] == []
    assert len(created["draft"]["nodes"]) == 4
    listed = (await app_client.get(f"{API}/workflows")).json()["items"]
    assert [item["id"] for item in listed] == [created["id"]]


async def test_creating_twice_makes_two_workflows(app_client: AsyncClient) -> None:
    first = (await app_client.post(f"{STARTERS}/hello/workflows")).json()
    second = (await app_client.post(f"{STARTERS}/hello/workflows")).json()

    assert first["id"] != second["id"]
    assert len((await app_client.get(f"{API}/workflows")).json()["items"]) == 2


async def test_a_starter_that_calls_another_creates_and_publishes_it_too(
    app_client: AsyncClient, engine_harness: EngineHarness
) -> None:
    response = await app_client.post(f"{STARTERS}/parent/workflows")

    assert response.status_code == 201, response.text
    created = response.json()
    (child,) = created["also_created"]
    assert child["name"] == "Hello, world"
    child_row = (await app_client.get(f"{API}/workflows/{child['id']}")).json()
    assert child_row["active_version_id"] is not None
    call = created["draft"]["nodes"][0]
    assert call["config"]["workflow_id"] == child["id"]

    # The new parent can be published and run, and it returns the child's answer.
    assert (await app_client.post(f"{API}/workflows/{created['id']}/publish")).status_code == 201
    run = await app_client.post(f"{API}/workflows/{created['id']}/runs", json={})
    assert run.status_code == 201, run.text
    await engine_harness.run_until_idle()
    finished = (await app_client.get(f"{API}/runs/{run.json()['id']}")).json()
    assert finished["status"] == "succeeded"
    assert finished["output"] == {"greeting": "Hello, from the parent!"}


async def test_every_starter_is_valid_publishable_and_runs(
    app_client: AsyncClient, engine_harness: EngineHarness, db: TestDatabase
) -> None:
    for item in (await app_client.get(STARTERS)).json():
        created = (await app_client.post(f"{STARTERS}/{item['key']}/workflows")).json()
        assert created["draft_issues"] == [], item["key"]
        published = await app_client.post(f"{API}/workflows/{created['id']}/publish")
        assert published.status_code == 201, (item["key"], published.text)
        run = await app_client.post(f"{API}/workflows/{created['id']}/runs", json={})
        assert run.status_code == 201, (item["key"], run.text)
    await engine_harness.run_until_idle()
    db.advance_time(timedelta(seconds=10))  # "Slow and steady" waits 3 seconds
    await engine_harness.run_until_idle()
    runs = (await app_client.get(f"{API}/runs", params={"limit": 200})).json()["items"]
    assert runs
    assert {run["status"] for run in runs if run["trigger_kind"] != "child"} <= {"succeeded"}


async def test_an_unknown_starter_is_404(app_client: AsyncClient) -> None:
    response = await app_client.post(f"{STARTERS}/nope/workflows")

    assert response.status_code == 404
