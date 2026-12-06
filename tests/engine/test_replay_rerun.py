"""Replay, Re-run and the lineage Idempotency-Key (ticket 28; spec "Cancellation, Replay and
Re-run" and "Idempotency and side effects").

Runs are built through the API and driven by `run_until_idle`. The HTTP calls go to the scripted
server: a path answers its queued replies in order and its last reply repeats. So a Step whose
call got a 500 the first time gets a 200 when it runs again, which is how a Replay can succeed.
"""

import uuid
from datetime import timedelta
from typing import Any

from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import Reply, ScriptedHttpServer
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
AUDIT = "/api/v1/audit-log"
DEAD_LETTER = "/api/v1/dead-letter"


async def _get(client: AsyncClient, path: str, **params: str) -> dict[str, Any]:
    response = await client.get(path, params=params or None)
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def _steps(client: AsyncClient, run_id: str) -> dict[str, dict[str, Any]]:
    body = await _get(client, f"{RUNS}/{run_id}/steps")
    return {step["node_key"]: step for step in body["items"]}


# One Attempt: a 500 is a retryable failure, so without this the Step would wait to retry.
ONE_ATTEMPT = {"max_attempts": 1, "base_delay_s": 1, "max_delay_s": 1}


def _http(key: str, url: str, **config: Any) -> dict[str, Any]:
    return node(key, "http", method="GET", url=url, **config)


def _flaky_draft(scripted: ScriptedHttpServer, *, retry: dict[str, Any] | None = None) -> Any:
    """a (always 200) -> b (a flaky call, unhandled failure when it fails) -> c."""
    flaky = _http("b", scripted.url("/flaky"))
    flaky["retry"] = retry or ONE_ATTEMPT
    return graph(
        [_http("a", scripted.url("/up")), flaky, node("c", "test.echo")],
        [edge("e_ab", "a", "b"), edge("e_bc", "b", "c")],
    )


async def _start(
    client: AsyncClient, workflow_id: str, payload: dict[str, Any] | None = None
) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": payload or {}})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _failed_flaky_run(
    client: AsyncClient,
    engine_harness: EngineHarness,
    scripted: ScriptedHttpServer,
    payload: dict[str, Any] | None = None,
) -> str:
    """Publish the flaky Workflow, run it once. Its flaky call gets the first scripted reply."""
    workflow_id = await publish_workflow(client, _flaky_draft(scripted))
    run_id = await _start(client, workflow_id, payload)
    await engine_harness.run_until_idle()
    run = await _get(client, f"{RUNS}/{run_id}")
    assert run["status"] == "failed", run
    return run_id


def _script_flaky(scripted: ScriptedHttpServer) -> None:
    """Upstream always answers 200. The flaky call fails once, then answers 200."""
    scripted.script("/up", Reply.json({"ok": 1}))
    scripted.script("/flaky", Reply.text("down", 500), Reply.json({"ok": 2}))


async def test_replay_reuses_upstream_steps_and_runs_the_failed_step_again(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    _script_flaky(scripted_http)
    failed_id = await _failed_flaky_run(client, engine_harness, scripted_http)
    failed = await _get(client, f"{RUNS}/{failed_id}")
    before = await _steps(client, failed_id)

    response = await client.post(f"{RUNS}/{failed_id}/replay")

    assert response.status_code == 201, response.text
    replay = response.json()
    assert replay["trigger_kind"] == "replay"
    assert replay["replay_of_run_id"] == failed_id
    assert replay["lineage_id"] == failed["lineage_id"]
    assert replay["workflow_version_id"] == failed["workflow_version_id"]
    await engine_harness.run_until_idle()

    run = await _get(client, f"{RUNS}/{replay['id']}")
    assert run["status"] == "succeeded"
    steps = await _steps(client, replay["id"])
    # The upstream Step is copied, not executed: attempt 0, same output, pointing at the original.
    assert steps["a"]["status"] == "succeeded"
    assert steps["a"]["attempt"] == 0
    assert steps["a"]["output"] == before["a"]["output"]
    assert steps["a"]["reused_from_step_id"] == before["a"]["id"]
    # The replay point and everything downstream run again.
    assert steps["b"]["status"] == "succeeded"
    assert steps["b"]["attempt"] == 1
    assert steps["b"]["reused_from_step_id"] is None
    assert steps["c"]["status"] == "succeeded"
    assert len(scripted_http.requests("/up")) == 1
    assert len(scripted_http.requests("/flaky")) == 2


async def test_replay_keeps_the_idempotency_key_of_the_lineage(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    _script_flaky(scripted_http)
    failed_id = await _failed_flaky_run(client, engine_harness, scripted_http)
    failed = await _get(client, f"{RUNS}/{failed_id}")
    replay_id = (await client.post(f"{RUNS}/{failed_id}/replay")).json()["id"]
    await engine_harness.run_until_idle()

    keys = [r.headers["idempotency-key"] for r in scripted_http.requests("/flaky")]
    assert keys == [f"{failed['lineage_id']}:b", f"{failed['lineage_id']}:b"]
    replay = await _get(client, f"{RUNS}/{replay_id}")
    assert replay["lineage_id"] == failed["lineage_id"]


async def test_the_idempotency_key_is_the_same_across_attempts(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    db: TestDatabase,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    scripted_http.script("/up", Reply.json({"ok": 1}))
    scripted_http.script("/flaky", Reply.text("down", 500), Reply.json({"ok": 2}))
    retry = {"max_attempts": 2, "base_delay_s": 1, "max_delay_s": 1}
    workflow_id = await publish_workflow(client, _flaky_draft(scripted_http, retry=retry))
    run_id = await _start(client, workflow_id)
    await engine_harness.run_until_idle()
    db.advance_time(timedelta(seconds=2))
    await engine_harness.run_until_idle()

    run = await _get(client, f"{RUNS}/{run_id}")
    assert run["status"] == "succeeded"
    keys = [r.headers["idempotency-key"] for r in scripted_http.requests("/flaky")]
    assert keys == [f"{run_id}:b", f"{run_id}:b"]


async def test_the_http_node_sends_its_own_idempotency_key_header_when_configured(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    scripted_http.script("/mine", Reply.json({"ok": 1}))
    scripted_http.script("/default", Reply.json({"ok": 1}))
    mine = _http("m", scripted_http.url("/mine"), headers={"Idempotency-Key": "caller-key"})
    workflow_id = await publish_workflow(
        client, graph([mine, _http("d", scripted_http.url("/default"))])
    )
    run_id = await _start(client, workflow_id)
    await engine_harness.run_until_idle()

    assert (await _get(client, f"{RUNS}/{run_id}"))["status"] == "succeeded"
    [explicit] = scripted_http.requests("/mine")
    [default] = scripted_http.requests("/default")
    assert explicit.headers["idempotency-key"] == "caller-key"
    assert default.headers["idempotency-key"] == f"{run_id}:d"


async def test_replayed_run_leaves_the_dead_letter_queue(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    _script_flaky(scripted_http)
    failed_id = await _failed_flaky_run(client, engine_harness, scripted_http)
    listed = await _get(client, DEAD_LETTER)
    assert [item["run_id"] for item in listed["items"]] == [failed_id]

    await client.post(f"{RUNS}/{failed_id}/replay")
    await engine_harness.run_until_idle()

    listed = await _get(client, DEAD_LETTER)
    assert [item for item in listed["items"] if item["run_id"] == failed_id] == []


async def test_replay_from_a_node_reruns_that_node_and_everything_downstream(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    _script_flaky(scripted_http)
    failed_id = await _failed_flaky_run(client, engine_harness, scripted_http)

    response = await client.post(f"{RUNS}/{failed_id}/replay", json={"from_node_key": "a"})
    assert response.status_code == 201, response.text
    await engine_harness.run_until_idle()

    steps = await _steps(client, response.json()["id"])
    assert steps["a"]["status"] == "succeeded"
    assert steps["a"]["attempt"] == 1
    assert steps["a"]["reused_from_step_id"] is None
    assert len(scripted_http.requests("/up")) == 2


async def test_replay_from_an_unknown_node_is_refused(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    _script_flaky(scripted_http)
    failed_id = await _failed_flaky_run(client, engine_harness, scripted_http)

    response = await client.post(f"{RUNS}/{failed_id}/replay", json={"from_node_key": "nope"})

    assert response.status_code == 422, response.text
    assert response.json()["code"] == "unknown_node"


async def test_replay_and_rerun_need_a_finished_run(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    scripted_http: ScriptedHttpServer,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    _script_flaky(scripted_http)
    workflow_id = await publish_workflow(client, _flaky_draft(scripted_http))
    running_id = await _start(client, workflow_id)

    replay = await client.post(f"{RUNS}/{running_id}/replay")
    rerun = await client.post(f"{RUNS}/{running_id}/rerun")

    assert replay.status_code == 409, replay.text
    assert replay.json()["code"] == "run_not_finished"
    assert rerun.status_code == 409, rerun.text
    assert rerun.json()["code"] == "run_not_finished"


async def test_replay_of_a_succeeded_run_is_refused(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    workflow_id = await publish_workflow(client, graph([node("a", output="A")]))
    run_id = await _start(client, workflow_id)
    await engine_harness.run_until_idle()

    response = await client.post(f"{RUNS}/{run_id}/replay")

    assert response.status_code == 409, response.text
    assert response.json()["code"] == "run_not_replayable"


async def test_replay_of_an_unknown_run_is_not_found(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    response = await client.post(f"{RUNS}/{uuid.uuid4()}/replay")

    assert response.status_code == 404, response.text


async def test_rerun_starts_a_fresh_lineage_on_the_current_version(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    _script_flaky(scripted_http)
    workflow_id = await publish_workflow(client, _flaky_draft(scripted_http))
    failed_id = await _start(client, workflow_id, {"order": 7})
    await engine_harness.run_until_idle()
    failed = await _get(client, f"{RUNS}/{failed_id}")
    assert failed["status"] == "failed"

    # Publish a new version with one more Step, so the Re-run must use it.
    newer = _flaky_draft(scripted_http)
    newer["nodes"].append(node("d", "test.echo"))
    newer["edges"].append(edge("e_cd", "c", "d"))
    patched = await client.patch(f"{WORKFLOWS}/{workflow_id}", json={"draft": newer})
    assert patched.status_code == 200, patched.text
    published = await client.post(f"{WORKFLOWS}/{workflow_id}/publish")
    assert published.status_code == 201, published.text

    response = await client.post(f"{RUNS}/{failed_id}/rerun")

    assert response.status_code == 201, response.text
    rerun = response.json()
    assert rerun["trigger_kind"] == "rerun"
    assert rerun["rerun_of_run_id"] == failed_id
    assert rerun["replay_of_run_id"] is None
    assert rerun["lineage_id"] == rerun["id"]
    assert rerun["trigger_payload"] == {"order": 7}
    assert rerun["workflow_version_id"] != failed["workflow_version_id"]
    await engine_harness.run_until_idle()

    run = await _get(client, f"{RUNS}/{rerun['id']}")
    assert run["status"] == "succeeded"
    steps = await _steps(client, rerun["id"])
    # Nothing is reused: every Step runs, and the new Step is there.
    assert steps["a"]["attempt"] == 1
    assert steps["a"]["reused_from_step_id"] is None
    assert steps["d"]["status"] == "succeeded"
    keys = [r.headers["idempotency-key"] for r in scripted_http.requests("/flaky")]
    assert keys == [f"{failed_id}:b", f"{rerun['id']}:b"]


async def test_replay_waits_in_the_queue_under_the_concurrency_cap(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    _script_flaky(scripted_http)
    workflow_id = await publish_workflow(client, _flaky_draft(scripted_http))
    patched = await client.patch(
        f"{WORKFLOWS}/{workflow_id}", json={"max_concurrent_runs": 1, "on_limit": "queue"}
    )
    assert patched.status_code == 200, patched.text
    failed_id = await _start(client, workflow_id)
    await engine_harness.run_until_idle()
    blocker_id = await _start(client, workflow_id)

    response = await client.post(f"{RUNS}/{failed_id}/replay")

    assert response.status_code == 201, response.text
    assert response.json()["status"] == "queued"
    replay_id = response.json()["id"]
    await engine_harness.run_until_idle()
    assert (await _get(client, f"{RUNS}/{blocker_id}"))["status"] == "succeeded"
    replay = await _get(client, f"{RUNS}/{replay_id}")
    assert replay["status"] == "succeeded"
    assert replay["replay_of_run_id"] == failed_id


async def test_replay_and_rerun_write_audit_entries(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    owner = await as_workspace(ws.id, "owner")
    _script_flaky(scripted_http)
    failed_id = await _failed_flaky_run(client, engine_harness, scripted_http)
    replay_id = (await client.post(f"{RUNS}/{failed_id}/replay")).json()["id"]
    rerun_id = (await client.post(f"{RUNS}/{failed_id}/rerun")).json()["id"]

    items = (await _get(owner, AUDIT))["items"]

    replayed = [item for item in items if item["action"] == "run.replayed"]
    reran = [item for item in items if item["action"] == "run.rerun"]
    assert [item["diff"]["source_run_id"] for item in replayed] == [failed_id]
    assert [item["diff"]["run_id"] for item in replayed] == [replay_id]
    assert [item["diff"]["source_run_id"] for item in reran] == [failed_id]
    assert [item["diff"]["run_id"] for item in reran] == [rerun_id]


async def test_a_step_skipped_before_the_replay_point_stays_skipped(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    """s emits `main`, so the `alt` branch is skipped. The flaky branch fails. The Replay copies
    the skipped Step as skipped (its Edge state says so), and does not run it."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    _script_flaky(scripted_http)
    flaky = _http("b", scripted_http.url("/flaky"))
    flaky["retry"] = ONE_ATTEMPT
    draft = graph(
        [node("s", output="S"), node("alt", "test.echo"), flaky, node("c", "test.echo")],
        [
            edge("e_alt", "s", "alt", port="alt"),
            edge("e_b", "s", "b"),
            edge("e_bc", "b", "c"),
        ],
    )
    failed_id = await _start(client, await publish_workflow(client, draft))
    await engine_harness.run_until_idle()
    before = await _steps(client, failed_id)
    assert before["alt"]["status"] == "skipped"

    replay_id = (await client.post(f"{RUNS}/{failed_id}/replay")).json()["id"]
    await engine_harness.run_until_idle()

    steps = await _steps(client, replay_id)
    assert steps["alt"]["status"] == "skipped"
    assert steps["alt"]["attempt"] == 0
    assert steps["alt"]["reused_from_step_id"] == before["alt"]["id"]
    assert steps["alt"]["edge_states"] == {"e_alt": "skipped"}
    assert steps["c"]["status"] == "succeeded"
    assert (await _get(client, f"{RUNS}/{replay_id}"))["status"] == "succeeded"


async def test_a_join_waits_for_the_replayed_branch_and_reads_the_copied_one(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    """c joins a (copied from the original Run) and b (re-run). Its Edge from a is already fired
    in the plan, so it waits only for b, and it reads a's original output."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    _script_flaky(scripted_http)
    flaky = _http("b", scripted_http.url("/flaky"))
    flaky["retry"] = ONE_ATTEMPT
    draft = graph(
        [_http("a", scripted_http.url("/up")), flaky, node("c", "test.echo")],
        [edge("e_ab", "a", "b"), edge("e_bc", "b", "c"), edge("e_ac", "a", "c")],
    )
    failed_id = await _start(client, await publish_workflow(client, draft))
    await engine_harness.run_until_idle()

    replay_id = (await client.post(f"{RUNS}/{failed_id}/replay")).json()["id"]
    await engine_harness.run_until_idle()

    steps = await _steps(client, replay_id)
    assert steps["a"]["reused_from_step_id"] is not None
    assert steps["c"]["status"] == "succeeded"
    assert steps["c"]["edge_states"] == {"e_ac": "fired", "e_bc": "fired"}
    assert steps["c"]["output"]["steps"]["a"]["output"]["body"] == {"ok": 1}
    assert len(scripted_http.requests("/up")) == 1
