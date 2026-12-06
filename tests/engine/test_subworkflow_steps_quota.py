"""A child Run counts toward Steps per day (ticket 51, spec "Body Workflows").

steps_per_day is 1 here. The parent's Sub-workflow Step has begun, so the day's Steps are used
up and the child's creation is refused.
"""

from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient

from autoworkflows.infra.settings import Settings
from tests.faults.support import steps_by_key
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"


async def _child_count(client: AsyncClient, body_id: str) -> int:
    items = (await client.get(f"{WORKFLOWS}/{body_id}/runs")).json()["items"]
    return sum(1 for item in items if item["trigger_kind"] == "child")


def sub(key: str, workflow_id: str) -> dict[str, Any]:
    return node(key, "subworkflow", workflow_id=workflow_id, input=None)


@pytest.fixture
def settings(db: TestDatabase, tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=db.owner_url,
        spa_dist_dir=tmp_path / "no-such-dist",
        aw_quota_steps_per_day=1,
    )


async def test_a_child_run_counts_toward_steps_per_day(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    """steps_per_day is 1 and the parent's Sub-workflow Step has begun, so the day's Steps are
    used up: the child's creation is refused and the parent Step fails as child_refused."""
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")
    body_id = await publish_workflow(client, graph([node("n")]), name="Body")
    parent_id = await publish_workflow(
        client,
        graph([sub("call", body_id), node("after", output=1)], [edge("e", "call", "after")]),
        name="Parent",
    )
    run_id = (await client.post(f"{WORKFLOWS}/{parent_id}/runs", json={})).json()["id"]

    await engine_harness.run_until_idle()

    steps = await steps_by_key(client, run_id)
    assert steps["call"]["error"]["error_class"] == "child_refused"
    assert await _child_count(client, body_id) == 0
