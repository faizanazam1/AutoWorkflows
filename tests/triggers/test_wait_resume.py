"""Wait-for-webhook (ticket 49): a Wait Step suspends with a one-time resume URL, and
POST /hooks/resume/{token} continues it. Driven through the HTTP API, the resume endpoint and
run_until_idle only. Time moves through db.advance_time; nothing sleeps.

The resume URL reaches the test through a downstream probe Step: a Delay runs first, the probe
depends on it, and by the time the probe runs the Wait is still waiting, so the probe reads
`steps.wait.resume_url` from its expression data.
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from httpx import AsyncClient

from autoworkflows.nodes.sdk import Complete, NodeResult, StepContext
from tests.faults.support import get_run, steps_by_key
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.nodes import HookNode
from tests.harness.workflows import edge, graph, node, publish_workflow

RUNS = "/api/v1/runs"
MIB = 1024 * 1024
URL_PREFIX = "http://localhost:8000/hooks/resume/"

Probe = Callable[[StepContext], Awaitable[NodeResult]]


def _graph(wait_config: dict[str, Any], *, error_edge: bool = False) -> dict[str, Any]:
    nodes = [
        node("wait", "wait", **wait_config),
        node("start", "delay", duration_s=1),
        node("probe", HookNode.type),
    ]
    edges = [edge("e_start", "start", "probe")]
    if error_edge:
        nodes.append(node("recover", output="recovered"))
        edges.append(edge("e_error", "wait", "recover", port="error"))
    return graph(nodes, edges)


async def _client(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def _start_and_suspend(
    client: AsyncClient,
    engine_harness: EngineHarness,
    draft: dict[str, Any],
    db: TestDatabase,
) -> tuple[str, str]:
    """Start a Run, let the Wait suspend, and return (run_id, resume_url) as the probe saw it."""
    workflow_id = await publish_workflow(client, draft)
    response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]

    seen: list[Any] = []

    async def probe(ctx: StepContext) -> NodeResult:
        seen.append(ctx.steps["wait"].get("resume_url"))
        return Complete(output={"probed": True})

    HookNode.hook = probe
    try:
        await engine_harness.run_until_idle()
        db.advance_time(timedelta(seconds=1))
        await engine_harness.run_until_idle()
    finally:
        HookNode.hook = None
    assert seen and seen[0] is not None, "the probe did not see a resume URL"
    url: str = seen[0]
    return run_id, url


def _token(url: str) -> str:
    return urlsplit(url).path.rsplit("/", 1)[1]


async def _steps(client: AsyncClient, run_id: str) -> dict[str, dict[str, Any]]:
    return await steps_by_key(client, run_id)


# ---- suspend and resume ----------------------------------------------------------------------


async def test_a_wait_step_suspends_and_exposes_a_resume_url(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    run_id, url = await _start_and_suspend(client, engine_harness, _graph({}), db)

    assert url.startswith(URL_PREFIX)
    assert len(_token(url)) == 43  # 32 random bytes, base64url, no padding
    assert (await _steps(client, run_id))["wait"]["status"] == "waiting"
    assert (await get_run(client, run_id))["status"] == "running"


async def test_a_resume_with_a_body_completes_the_wait_with_that_body_as_output(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    app_client: AsyncClient,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    run_id, url = await _start_and_suspend(client, engine_harness, _graph({}), db)

    response = await app_client.post(urlsplit(url).path, json={"approved": True, "by": "ops"})
    assert response.status_code == 202, response.text

    await engine_harness.run_until_idle()
    steps = await _steps(client, run_id)
    assert steps["wait"]["status"] == "succeeded"
    assert steps["wait"]["output"] == {"approved": True, "by": "ops"}
    assert (await get_run(client, run_id))["status"] == "succeeded"


async def test_a_second_resume_returns_409(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    app_client: AsyncClient,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    _run_id, url = await _start_and_suspend(client, engine_harness, _graph({}), db)
    path = urlsplit(url).path

    first = await app_client.post(path, json={"n": 1})
    assert first.status_code == 202, first.text
    second = await app_client.post(path, json={"n": 2})

    assert second.status_code == 409
    assert second.json()["code"] == "already_resumed"


async def test_an_unknown_token_returns_404(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
) -> None:
    await _client(workspace_factory, as_workspace)
    response = await app_client.post("/hooks/resume/not-a-real-token", json={})
    assert response.status_code == 404
    assert response.json()["code"] == "unknown_resume_token"


async def test_a_body_over_1_mb_returns_413_and_the_wait_stays_waiting(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    app_client: AsyncClient,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    run_id, url = await _start_and_suspend(client, engine_harness, _graph({}), db)
    too_big = b'{"x":"' + b"a" * MIB + b'"}'

    response = await app_client.post(
        urlsplit(url).path,
        content=too_big,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413
    assert response.json()["code"] == "payload_too_large"
    assert (await _steps(client, run_id))["wait"]["status"] == "waiting"


async def test_a_wait_without_a_timeout_never_times_out(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    run_id, _url = await _start_and_suspend(client, engine_harness, _graph({}), db)

    # Well under the Run's own timeout (a day by default): only the Wait's timer could end it.
    db.advance_time(timedelta(hours=2))
    await engine_harness.run_until_idle()

    assert (await _steps(client, run_id))["wait"]["status"] == "waiting"


# ---- timeout ---------------------------------------------------------------------------------


async def test_a_timeout_fails_the_wait_as_wait_timeout_and_takes_the_error_edge(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    app_client: AsyncClient,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    run_id, url = await _start_and_suspend(
        client, engine_harness, _graph({"timeout_s": 60}, error_edge=True), db
    )

    # _start_and_suspend already moved the clock one second past the suspend.
    db.advance_time(timedelta(seconds=58))
    await engine_harness.run_until_idle()
    assert (await _steps(client, run_id))["wait"]["status"] == "waiting"

    db.advance_time(timedelta(seconds=1))
    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["wait"]["status"] == "failed"
    assert steps["wait"]["error"]["error_class"] == "wait_timeout"
    assert steps["wait"]["handled"] is True
    assert steps["recover"]["status"] == "succeeded"
    assert (await get_run(client, run_id))["status"] == "succeeded"

    # The Wait has left waiting, so its token no longer resumes it.
    late = await app_client.post(urlsplit(url).path, json={"late": True})
    assert late.status_code == 409
    assert late.json()["code"] == "not_waiting"


async def test_a_timeout_without_an_error_edge_fails_the_run(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    run_id, _url = await _start_and_suspend(client, engine_harness, _graph({"timeout_s": 5}), db)

    # Five seconds from the suspend: _start_and_suspend has already moved the clock one.
    db.advance_time(timedelta(seconds=4))
    await engine_harness.run_until_idle()

    steps = await _steps(client, run_id)
    assert steps["wait"]["error"]["error_class"] == "wait_timeout"
    run = await get_run(client, run_id)
    assert run["status"] == "failed"
    assert run["failure_reason"] == "step_failed"


# ---- secrecy ---------------------------------------------------------------------------------


async def test_the_resume_token_is_not_in_run_events_or_step_data(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    app_client: AsyncClient,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    run_id, url = await _start_and_suspend(client, engine_harness, _graph({}), db)
    token = _token(url)

    await app_client.post(urlsplit(url).path, json={"ok": True})
    await engine_harness.run_until_idle()

    events = await client.get(f"{RUNS}/{run_id}/events", params={"limit": "500"})
    steps = await client.get(f"{RUNS}/{run_id}/steps")
    assert events.status_code == 200 and steps.status_code == 200
    assert token not in events.text
    assert token not in steps.text


async def test_a_wait_timeout_outside_its_bounds_is_refused_at_publish(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    """timeout_s is optional, and when set it is 1 second to 30 days."""
    client = await _client(workspace_factory, as_workspace)
    for bad in (0, 31 * 24 * 60 * 60 + 1):
        created = await client.post(
            "/api/v1/workflows",
            json={"name": "Bad wait", "draft": graph([node("wait", "wait", timeout_s=bad)])},
        )
        assert created.status_code == 201, created.text
        published = await client.post(f"/api/v1/workflows/{created.json()['id']}/publish")
        assert published.status_code == 422, (bad, published.text)
        assert published.json()["code"] == "graph_invalid"
