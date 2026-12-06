"""Child Runs and the daily quotas (ticket 51, spec "Body Workflows").

Child Runs count toward Steps per day and not Runs per day. Each test overrides one quota in
settings; the module fixture is used by every test here.
"""

from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from autoworkflows.infra.settings import Settings
from tests.faults.support import get_run
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"


def sub(key: str, workflow_id: str) -> dict[str, Any]:
    return node(key, "subworkflow", workflow_id=workflow_id, input=None)


async def _child_count(client: AsyncClient, body_id: str) -> int:
    items = (await client.get(f"{WORKFLOWS}/{body_id}/runs")).json()["items"]
    return sum(1 for item in items if item["trigger_kind"] == "child")


@pytest.fixture
def settings(db: TestDatabase, tmp_path: Path) -> Settings:
    # One Run a day; Steps are not limited here. Every Run and Step in this module fits.
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db.owner_url,
        spa_dist_dir=tmp_path / "no-such-dist",
        aw_quota_runs_per_day=1,
    )


async def test_a_child_run_does_not_count_toward_runs_per_day(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """runs_per_day is 1: the parent Run uses the day's only Run, and its child still starts."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    body_id = await publish_workflow(client, graph([node("n")]), name="Body")
    parent_id = await publish_workflow(client, graph([sub("call", body_id)]), name="Parent")
    run_id = (await client.post(f"{WORKFLOWS}/{parent_id}/runs", json={})).json()["id"]

    await engine_harness.run_until_idle()

    assert (await get_run(client, run_id))["status"] == "succeeded"
    assert await _child_count(client, body_id) == 1
