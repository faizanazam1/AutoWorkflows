"""Polling Triggers (ticket 54, spec "Triggers" and "Idempotency"; engine-design.md "Polling").

A poll Trigger fetches a URL on an interval, finds the items in the response, and starts one Run
per item it has not seen before. The first successful poll is the Baseline: it records the items
and starts nothing. Time moves with db.set_time; nothing sleeps. Requests go to the scripted local
server through the test SSRF policy, like the HTTP Node tests.
"""

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from autoworkflows.engine.retention import prune_poll_seen_keys
from autoworkflows.triggers.poll import key_hash
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import FakeResolver, Reply, ScriptedHttpServer
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
TRIGGERS = "/api/v1/triggers"
CREDENTIALS = "/api/v1/credentials"
START = datetime(2026, 1, 1, tzinfo=UTC)
FIVE_MIN = timedelta(minutes=5)
ITEMS_PATH = "/items"


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=UTC)


def _echo_graph() -> dict[str, Any]:
    return graph([node("e", "test.echo")])


def _config(url: str, **extra: Any) -> dict[str, Any]:
    config: dict[str, Any] = {
        "request": {"url": url},
        "items": "items",
        "dedupe_key": "id",
        "interval_s": 300,
    }
    config.update(extra)
    return config


def _items(*ids: str) -> Reply:
    return Reply.json({"items": [{"id": item_id, "n": index} for index, item_id in enumerate(ids)]})


async def _live_poll(
    editor: AsyncClient, config: dict[str, Any], name: str = "Poller"
) -> tuple[str, dict[str, Any]]:
    """A published, enabled Workflow with one poll Trigger. Returns (workflow_id, trigger)."""
    workflow_id = await publish_workflow(editor, _echo_graph(), name=name)
    enabled = await editor.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert enabled.status_code == 200, enabled.text
    created = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "poll", "config": config}
    )
    assert created.status_code == 201, created.text
    trigger: dict[str, Any] = created.json()
    return workflow_id, trigger


async def _trigger_body(editor: AsyncClient, workflow_id: str) -> dict[str, Any]:
    response = await editor.get(f"{WORKFLOWS}/{workflow_id}/triggers")
    assert response.status_code == 200, response.text
    trigger: dict[str, Any] = response.json()["items"][0]
    return trigger


async def _poll_runs(db: TestDatabase, workflow_id: str) -> list[dict[str, Any]]:
    async with db.owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT trigger_kind, trigger_payload, idempotency_key FROM runs "
                "WHERE workflow_id = CAST(:w AS uuid) AND trigger_kind = 'poll' "
                "ORDER BY created_at, id"
            ),
            {"w": workflow_id},
        )
        return [dict(row) for row in rows.mappings().all()]


async def _seen_count(db: TestDatabase, trigger_id: str) -> int:
    async with db.owner_engine.connect() as conn:
        count = await conn.execute(
            text("SELECT count(*) FROM poll_seen_keys WHERE trigger_id = CAST(:t AS uuid)"),
            {"t": trigger_id},
        )
        return int(count.scalar_one())


async def _poll_job_count(db: TestDatabase) -> int:
    async with db.owner_engine.connect() as conn:
        count = await conn.execute(text("SELECT count(*) FROM jobs WHERE kind = 'poll_trigger'"))
        return int(count.scalar_one())


async def _round(harness: EngineHarness, db: TestDatabase, at: datetime) -> None:
    """One scheduler tick at `at`, then the poll Jobs it enqueued, then the Runs they started."""
    db.set_time(at)
    await harness.scheduler_tick()
    await harness.run_jobs_until_idle()
    await harness.run_until_idle()


async def _editor(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


# ---- the API ---------------------------------------------------------------------------------


async def test_a_poll_trigger_is_created_due_now_and_shows_no_url(
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(START)
    _, trigger = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))

    assert trigger["kind"] == "poll"
    assert trigger["url"] is None
    assert trigger["disabled_reason"] is None
    assert trigger["consecutive_failures"] == 0
    assert trigger["next_fire_at"] is not None
    assert datetime.fromisoformat(trigger["next_fire_at"]) == START


async def test_an_interval_under_five_minutes_is_refused(
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(editor, _echo_graph())

    short = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers",
        json={"kind": "poll", "config": _config(scripted_http.url(ITEMS_PATH), interval_s=299)},
    )
    assert short.status_code == 422, short.text
    assert short.json()["code"] == "invalid_trigger_config"
    assert short.json()["errors"][0]["code"] == "poll_interval_too_short"

    minimum = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers",
        json={"kind": "poll", "config": _config(scripted_http.url(ITEMS_PATH), interval_s=300)},
    )
    assert minimum.status_code == 201, minimum.text


async def test_a_bad_expression_is_refused_with_its_path(
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(editor, _echo_graph())

    for field, bad in (("items", "items[["), ("dedupe_key", "id +")):
        config = _config(scripted_http.url(ITEMS_PATH))
        config[field] = bad
        response = await editor.post(
            f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "poll", "config": config}
        )
        assert response.status_code == 422, response.text
        error = response.json()["errors"][0]
        assert error["code"] == "expression_invalid"
        assert error["path"] == f"config/{field}"


async def test_a_request_url_must_be_http_or_https(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(editor, _echo_graph())
    response = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers",
        json={"kind": "poll", "config": _config("ftp://api.scripted.test/items")},
    )
    assert response.status_code == 422, response.text
    assert response.json()["errors"][0]["code"] == "poll_invalid"


async def test_a_credential_that_is_not_in_the_workspace_is_refused(
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id = await publish_workflow(editor, _echo_graph())
    config = _config(scripted_http.url(ITEMS_PATH))
    config["request"]["credential_id"] = "00000000-0000-4000-8000-000000000001"
    response = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "poll", "config": config}
    )
    assert response.status_code == 422, response.text
    assert response.json()["errors"][0]["code"] == "credential_not_found"


# ---- the Baseline and new items --------------------------------------------------------------


async def test_the_baseline_poll_records_existing_items_and_starts_no_runs(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    scripted_http.script(ITEMS_PATH, _items("a", "b", "c"))
    workflow_id, trigger = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))

    await _round(engine_harness, db, START)

    assert await _poll_runs(db, workflow_id) == []
    assert await _seen_count(db, trigger["id"]) == 3
    assert len(scripted_http.requests(ITEMS_PATH)) == 1


async def test_a_single_item_response_is_one_item_not_a_failure(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    # JSONata returns a one-element array path as the element itself; that is one item.
    editor = await _editor(workspace_factory, as_workspace)
    scripted_http.script(ITEMS_PATH, _items("only"))
    _, trigger = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))

    await _round(engine_harness, db, START)

    assert await _seen_count(db, trigger["id"]) == 1
    assert (await _trigger_body(editor, trigger["workflow_id"]))["consecutive_failures"] == 0


async def test_a_new_item_starts_exactly_one_run_keyed_by_its_dedupe_key(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    scripted_http.script(ITEMS_PATH, _items("a"), _items("a", "b"))
    workflow_id, trigger = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))
    await _round(engine_harness, db, START)

    await _round(engine_harness, db, START + FIVE_MIN)

    runs = await _poll_runs(db, workflow_id)
    assert len(runs) == 1
    assert runs[0]["trigger_payload"] == {"item": {"id": "b", "n": 1}, "key": "b"}
    assert runs[0]["idempotency_key"] == f"poll:{trigger['id']}:{key_hash('b')}"
    assert key_hash("b") == hashlib.sha256(b'"b"').hexdigest()


async def test_a_repeated_poll_does_not_start_the_same_item_again(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    scripted_http.script(ITEMS_PATH, _items("a"), _items("a", "b"))
    workflow_id, _ = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))
    await _round(engine_harness, db, START)
    await _round(engine_harness, db, START + FIVE_MIN)

    for step in (2, 3, 4):
        await _round(engine_harness, db, START + step * FIVE_MIN)

    assert [run["trigger_payload"]["key"] for run in await _poll_runs(db, workflow_id)] == ["b"]
    assert len(scripted_http.requests(ITEMS_PATH)) == 5


async def test_at_most_fifty_runs_per_poll_and_the_rest_on_the_next_polls(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    everything = [f"i{index:03d}" for index in range(120)]
    scripted_http.script(ITEMS_PATH, _items(), _items(*everything))
    workflow_id, _ = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))
    await _round(engine_harness, db, START)

    await _round(engine_harness, db, START + FIVE_MIN)
    assert len(await _poll_runs(db, workflow_id)) == 50

    await _round(engine_harness, db, START + 2 * FIVE_MIN)
    assert len(await _poll_runs(db, workflow_id)) == 100

    await _round(engine_harness, db, START + 3 * FIVE_MIN)
    keys = [run["trigger_payload"]["key"] for run in await _poll_runs(db, workflow_id)]
    assert keys == everything, "each item starts one Run, in item order"


async def test_two_concurrent_ticks_enqueue_one_poll_job(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id, trigger = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))
    db.set_time(START)
    other = engine_harness.new_worker("other-loop")

    await asyncio.gather(
        engine_harness.scheduler_tick(), other.scheduler_tick(), engine_harness.scheduler_tick()
    )

    assert await _poll_job_count(db) == 1
    assert await _seen_count(db, trigger["id"]) == 0, "the Job has not run yet"
    body = await _trigger_body(editor, workflow_id)
    assert datetime.fromisoformat(body["next_fire_at"]) == START + FIVE_MIN


# ---- failures --------------------------------------------------------------------------------


async def test_ten_consecutive_failures_disable_the_trigger_with_the_reason(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    scripted_http.script(ITEMS_PATH, *[Reply.text("down", status=500)] * 10)
    workflow_id, _ = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))

    for step in range(9):
        await _round(engine_harness, db, START + step * FIVE_MIN)
    nine = await _trigger_body(editor, workflow_id)
    assert nine["consecutive_failures"] == 9
    assert nine["disabled_reason"] is None

    await _round(engine_harness, db, START + 9 * FIVE_MIN)
    disabled = await _trigger_body(editor, workflow_id)
    assert disabled["consecutive_failures"] == 10
    assert disabled["disabled_reason"] is not None
    assert "http_500" in disabled["disabled_reason"]
    assert disabled["next_fire_at"] is None

    await _round(engine_harness, db, START + 20 * FIVE_MIN)
    assert len(scripted_http.requests(ITEMS_PATH)) == 10, "a disabled trigger is not polled"


async def test_an_ssrf_blocked_url_counts_as_a_failure(
    db: TestDatabase,
    engine_harness: EngineHarness,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    fake_dns: FakeResolver,
) -> None:
    # private.test resolves to 10.0.0.5, which the strict guard refuses.
    editor = await _editor(workspace_factory, as_workspace)
    workflow_id, _ = await _live_poll(editor, _config("http://private.test/items"))

    await _round(engine_harness, db, START)

    body = await _trigger_body(editor, workflow_id)
    assert body["consecutive_failures"] == 1
    assert body["disabled_reason"] is None
    assert await _poll_runs(db, workflow_id) == []


async def test_a_success_resets_the_failure_count(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    failing = [Reply.text("down", status=500)] * 9
    scripted_http.script(ITEMS_PATH, *failing, _items("a"), *failing, _items("a"))
    workflow_id, _ = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))

    step = 0
    for _ in range(9):
        await _round(engine_harness, db, START + step * FIVE_MIN)
        step += 1
    await _round(engine_harness, db, START + step * FIVE_MIN)  # the success
    step += 1
    assert (await _trigger_body(editor, workflow_id))["consecutive_failures"] == 0

    for _ in range(9):
        await _round(engine_harness, db, START + step * FIVE_MIN)
        step += 1
    body = await _trigger_body(editor, workflow_id)
    assert body["consecutive_failures"] == 9
    assert body["disabled_reason"] is None


async def test_a_disabled_workflow_is_not_polled_and_its_first_poll_after_enabling_is_a_baseline(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    scripted_http.script(ITEMS_PATH, _items("a"), _items("a", "b", "c"))
    workflow_id, trigger = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))
    await _round(engine_harness, db, START)
    disabled = await editor.post(f"{WORKFLOWS}/{workflow_id}/disable")
    assert disabled.status_code == 200, disabled.text

    await _round(engine_harness, db, START + FIVE_MIN)
    assert len(scripted_http.requests(ITEMS_PATH)) == 1, "no request while the workflow is off"

    enabled = await editor.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert enabled.status_code == 200, enabled.text
    await _round(engine_harness, db, START + 2 * FIVE_MIN)

    assert await _poll_runs(db, workflow_id) == [], "b and c existed while it was off: baseline"
    assert await _seen_count(db, trigger["id"]) == 3


async def test_editing_the_request_takes_a_new_baseline(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    scripted_http.script(ITEMS_PATH, _items("a"))
    scripted_http.script("/v2/items", _items("x", "y"))
    workflow_id, trigger = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))
    await _round(engine_harness, db, START)

    edited = await editor.patch(
        f"{TRIGGERS}/{trigger['id']}", json={"config": _config(scripted_http.url("/v2/items"))}
    )
    assert edited.status_code == 200, edited.text
    await _round(engine_harness, db, START + FIVE_MIN)

    assert await _poll_runs(db, workflow_id) == []
    assert await _seen_count(db, trigger["id"]) == 3


async def test_saving_a_disabled_trigger_re_enables_it_with_a_fresh_baseline(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    scripted_http.script(ITEMS_PATH, *[Reply.text("down", status=500)] * 10)
    workflow_id, trigger = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))
    for step in range(10):
        await _round(engine_harness, db, START + step * FIVE_MIN)
    assert (await _trigger_body(editor, workflow_id))["disabled_reason"] is not None

    scripted_http.script(ITEMS_PATH, _items("a", "b"))
    edited = await editor.patch(
        f"{TRIGGERS}/{trigger['id']}", json={"config": _config(scripted_http.url(ITEMS_PATH))}
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["disabled_reason"] is None
    await _round(engine_harness, db, START + 20 * FIVE_MIN)

    assert await _poll_runs(db, workflow_id) == []
    assert await _seen_count(db, trigger["id"]) == 2


# ---- credentials -----------------------------------------------------------------------------


async def test_the_credential_is_injected_into_the_poll_request(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    editor = await as_workspace(ws.id, "editor")
    created = await owner.post(
        CREDENTIALS, json={"name": "feed", "kind": "bearer", "secret": {"token": "tok-poll-1"}}
    )
    assert created.status_code == 201, created.text
    config = _config(scripted_http.url(ITEMS_PATH))
    config["request"]["credential_id"] = created.json()["id"]
    config["request"]["query"] = {"since": "today"}
    scripted_http.script(ITEMS_PATH, _items("a"))
    await _live_poll(editor, config)

    await _round(engine_harness, db, START)

    request = scripted_http.requests(ITEMS_PATH)[0]
    assert request.headers["authorization"] == "Bearer tok-poll-1"
    assert request.target == f"{ITEMS_PATH}?since=today"


# ---- retention -------------------------------------------------------------------------------


async def test_pruning_keeps_the_newest_keys_and_drops_those_older_than_the_window(
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    db.set_time(START)
    _, trigger = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))
    async with db.owner_engine.begin() as conn:
        workspace_id = (
            await conn.execute(
                text("SELECT workspace_id FROM triggers WHERE id = CAST(:t AS uuid)"),
                {"t": trigger["id"]},
            )
        ).scalar_one()
        # Five recent keys, one hour apart (recent0 newest), and one key older than the window.
        for index in range(5):
            await conn.execute(
                text(
                    "INSERT INTO poll_seen_keys "
                    "(id, workspace_id, trigger_id, key_hash, first_seen_at) "
                    "VALUES (gen_random_uuid(), :w, CAST(:t AS uuid), :k, :at)"
                ),
                {
                    "w": workspace_id,
                    "t": trigger["id"],
                    "k": key_hash(f"recent{index}"),
                    "at": START - timedelta(hours=index),
                },
            )
        await conn.execute(
            text(
                "INSERT INTO poll_seen_keys "
                "(id, workspace_id, trigger_id, key_hash, first_seen_at) "
                "VALUES (gen_random_uuid(), :w, CAST(:t AS uuid), :k, :at)"
            ),
            {
                "w": workspace_id,
                "t": trigger["id"],
                "k": key_hash("ancient"),
                "at": START - timedelta(days=31),
            },
        )

    removed = await prune_poll_seen_keys(
        db.engine_engine,
        max_age=timedelta(days=30),
        keep_per_trigger=3,
        batch_size=2,
    )

    assert removed == 3
    async with db.owner_engine.connect() as conn:
        left = await conn.execute(
            text(
                "SELECT key_hash FROM poll_seen_keys WHERE trigger_id = CAST(:t AS uuid) "
                "ORDER BY first_seen_at DESC"
            ),
            {"t": trigger["id"]},
        )
        assert [row[0] for row in left.all()] == [key_hash(f"recent{i}") for i in range(3)]


async def test_a_baseline_with_more_keys_than_the_cap_keeps_only_the_newest_after_prune(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    editor = await _editor(workspace_factory, as_workspace)
    scripted_http.script(ITEMS_PATH, _items(*[f"k{i}" for i in range(12)]))
    _, trigger = await _live_poll(editor, _config(scripted_http.url(ITEMS_PATH)))
    await _round(engine_harness, db, START)
    assert await _seen_count(db, trigger["id"]) == 12

    removed = await prune_poll_seen_keys(
        db.engine_engine,
        max_age=timedelta(days=30),
        keep_per_trigger=10,
        batch_size=5,
    )

    assert removed == 2
    assert await _seen_count(db, trigger["id"]) == 10
