"""The example in examples/ (ticket 06): a GitHub releases polling Trigger to a Discord Node.

The test imports the committed export file exactly as it is on disk (examples/
github-releases-to-discord.json), creates the `discord_webhook` Credential the file names, adds the
polling Trigger that examples/README.md describes, and drives the polls on the engine harness. The
scripted server stands in for api.github.com and for the Discord webhook, so the test asserts on
the requests they receive. The only change to the README's Trigger config is its URL, which points
at the scripted server.
"""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import Reply, ScriptedHttpServer

# The Discord origin seam: an autouse fixture of the Discord Node tests, applied here too.
from tests.nodes.test_discord import scripted_discord  # noqa: F401

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "github-releases-to-discord.json"
API = "/api/v1"
CREDENTIALS = f"{API}/credentials"
WORKFLOWS = f"{API}/workflows"
RUNS = f"{API}/runs"
RELEASES_PATH = "/repos/example/widgets/releases"
WEBHOOK_PATH = "/api/webhooks/111222333444555666/example-webhook-token"
START = datetime(2026, 1, 1, tzinfo=UTC)
FIVE_MIN = timedelta(minutes=5)

FIRST = {
    "id": 1001,
    "name": "One",
    "tag_name": "v1.0.0",
    "html_url": "https://github.com/example/widgets/releases/tag/v1.0.0",
}
SECOND = {
    "id": 1002,
    "name": "Two",
    "tag_name": "v1.1.0",
    "html_url": "https://github.com/example/widgets/releases/tag/v1.1.0",
}
SECOND_MESSAGE = "New release Two (v1.1.0): https://github.com/example/widgets/releases/tag/v1.1.0"


async def _round(harness: EngineHarness, db: TestDatabase, at: datetime) -> None:
    """One scheduler tick at `at`, then the poll Jobs it enqueued, then the Runs they started."""
    db.set_time(at)
    await harness.scheduler_tick()
    await harness.run_jobs_until_idle()
    await harness.run_until_idle()


async def _poll_runs(db: TestDatabase, workflow_id: str) -> list[dict[str, Any]]:
    async with db.owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT id, trigger_payload FROM runs "
                "WHERE workflow_id = CAST(:w AS uuid) AND trigger_kind = 'poll' "
                "ORDER BY created_at, id"
            ),
            {"w": workflow_id},
        )
        return [dict(row) for row in rows.mappings().all()]


async def test_the_example_posts_each_new_release_to_discord_once(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    ws = await workspace_factory.create()
    owner: AsyncClient = await as_workspace(ws.id, "owner")

    webhook = await owner.post(
        CREDENTIALS,
        json={
            "name": "Discord",
            "kind": "discord_webhook",
            "secret": {"url": scripted_http.url(WEBHOOK_PATH)},
        },
    )
    assert webhook.status_code == 201, webhook.text

    document = json.loads(EXAMPLE.read_bytes())
    imported = await owner.post(f"{WORKFLOWS}/import", json=document)
    assert imported.status_code == 201, imported.text
    assert imported.json()["draft_issues"] == []
    workflow_id: str = imported.json()["id"]

    published = await owner.post(f"{WORKFLOWS}/{workflow_id}/publish")
    assert published.status_code == 201, published.text
    enabled = await owner.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert enabled.status_code == 200, enabled.text

    # The README's Trigger config, with the URL pointed at the scripted server.
    config: dict[str, Any] = {
        "request": {
            "method": "GET",
            "url": scripted_http.url(RELEASES_PATH),
            "headers": {
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        },
        "items": "$",
        "dedupe_key": "id",
        "interval_s": 300,
    }
    created = await owner.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "poll", "config": config}
    )
    assert created.status_code == 201, created.text

    # The baseline sees the first release and starts nothing. The second poll sees one more.
    scripted_http.script(
        RELEASES_PATH,
        Reply.json([FIRST]),
        Reply.json([SECOND, FIRST]),
    )
    scripted_http.script(
        WEBHOOK_PATH,
        Reply.json({"id": "5001"}),
    )

    await _round(engine_harness, db, START)
    assert await _poll_runs(db, workflow_id) == []
    assert scripted_http.requests(WEBHOOK_PATH) == []

    await _round(engine_harness, db, START + FIVE_MIN)
    [run] = await _poll_runs(db, workflow_id)
    assert run["trigger_payload"]["key"] == SECOND["id"]
    assert run["trigger_payload"]["item"]["tag_name"] == "v1.1.0"

    steps = await owner.get(f"{RUNS}/{run['id']}/steps")
    assert steps.status_code == 200, steps.text
    by_key = {step["node_key"]: step for step in steps.json()["items"]}
    assert by_key["shape"]["output"] == SECOND_MESSAGE
    assert by_key["discord"]["status"] == "succeeded", by_key
    [post] = scripted_http.requests(WEBHOOK_PATH)
    assert json.loads(post.body) == {"content": SECOND_MESSAGE}

    # A third poll sees the same two releases: no new Run and no second post.
    await _round(engine_harness, db, START + 2 * FIVE_MIN)
    assert [r["id"] for r in await _poll_runs(db, workflow_id)] == [run["id"]]
    assert len(scripted_http.requests(WEBHOOK_PATH)) == 1
