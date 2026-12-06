"""Error workflow and quotas (ticket 29, spec "Error workflow"): an Error run counts against the
quotas like any Run. A refused Error run is logged on the failed Run and does not undo its
failure."""

from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from autoworkflows.infra.settings import Settings
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
WORKSPACE = "/api/v1/workspace"


@pytest.fixture
def settings(db: TestDatabase, tmp_path: Path) -> Settings:
    # Overrides the conftest fixture for this module: the engine harness takes its quotas from
    # here. One Run per day: the failing Run uses it up.
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db.owner_url,
        spa_dist_dir=tmp_path / "no-such-dist",
        aw_quota_runs_per_day=1,
    )


async def _runs_of(client: AsyncClient, workflow_id: str) -> list[dict[str, Any]]:
    response = await client.get(f"{WORKFLOWS}/{workflow_id}/runs")
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


async def test_a_refused_error_run_is_logged_and_the_failed_run_still_fails(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner", user_id=ws.owner_user_id)
    alerts_id = await publish_workflow(owner, graph([node("alert")]), name="Alerts")
    assert (await owner.post(f"{WORKFLOWS}/{alerts_id}/enable")).status_code == 200
    failing_id = await publish_workflow(
        owner, graph([node("a", outcome="fail", error_class="boom")]), name="Failing"
    )
    assert (
        await owner.patch(WORKSPACE, json={"settings": {"error_workflow_id": alerts_id}})
    ).status_code == 200

    started = await owner.post(f"{WORKFLOWS}/{failing_id}/runs", json={"payload": {}})
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]
    await engine_harness.run_until_idle()

    failed = (await owner.get(f"{RUNS}/{run_id}")).json()
    assert failed["status"] == "failed"
    assert failed["failure_reason"] == "step_failed"
    assert await _runs_of(owner, alerts_id) == []
    events = (await owner.get(f"{RUNS}/{run_id}/events")).json()["items"]
    logs = [event for event in events if event["kind"] == "log"]
    assert any(event["data"].get("quota") == "runs_per_day" for event in logs), events
