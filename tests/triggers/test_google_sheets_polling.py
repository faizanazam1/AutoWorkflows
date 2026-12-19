"""A polling Trigger over a Google Sheet, with a google_service_account Credential (ticket 07,
"Polling"). The poll reads `values.get`, and each row is an item keyed by its row number. The
Baseline records the rows in the sheet and starts nothing; a row appended later starts exactly one
Run; a repeat poll starts none. Time moves with db.set_time; nothing sleeps.
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import AsyncClient
from sqlalchemy import text

import autoworkflows.domain.credentials as credential_rules
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import Reply, ScriptedHttpServer
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
CREDENTIALS = "/api/v1/credentials"
TOKEN_PATH = "/token"
READ_PATH = "/v4/spreadsheets/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms/values/Sheet1%21A%3AD"
START = datetime(2026, 1, 1, tzinfo=UTC)
FIVE_MIN = timedelta(minutes=5)
ROWS_EXPR = '$map(values, function($v, $i) { {"row": $i + 1, "values": $v} })'


@pytest.fixture(scope="module")
def pem() -> str:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")


@pytest.fixture(autouse=True)
def google_token_endpoint(
    monkeypatch: pytest.MonkeyPatch, scripted_http: ScriptedHttpServer
) -> None:
    monkeypatch.setattr(
        credential_rules,
        "GOOGLE_TOKEN_URIS",
        (*credential_rules.GOOGLE_TOKEN_URIS, scripted_http.url(TOKEN_PATH)),
    )


@pytest_asyncio.fixture(loop_scope="function")
async def owner_and_editor(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> tuple[AsyncClient, AsyncClient]:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "owner"), await as_workspace(ws.id, "editor")


def _key_json(pem: str, token_uri: str) -> str:
    return json.dumps(
        {
            "type": "service_account",
            "private_key_id": "key-1",
            "private_key": pem,
            "client_email": "sheets-bot@demo-project.iam.gserviceaccount.com",
            "token_uri": token_uri,
        },
        indent=2,
    )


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
                "SELECT trigger_payload FROM runs "
                "WHERE workflow_id = CAST(:w AS uuid) AND trigger_kind = 'poll' ORDER BY created_at"
            ),
            {"w": workflow_id},
        )
        return [dict(row) for row in rows.mappings().all()]


def _sheet(*rows: list[str]) -> Reply:
    return Reply.json({"range": "Sheet1!A1:D9", "majorDimension": "ROWS", "values": list(rows)})


async def test_a_google_sheet_is_polled_for_new_rows_with_the_service_account_token(
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    pem: str,
    owner_and_editor: tuple[AsyncClient, AsyncClient],
) -> None:
    owner, editor = owner_and_editor
    created = await owner.post(
        CREDENTIALS,
        json={
            "name": "sheet-feed",
            "kind": "google_service_account",
            "secret": {"key_json": _key_json(pem, scripted_http.url(TOKEN_PATH))},
        },
    )
    assert created.status_code == 201, created.text
    scripted_http.script(
        TOKEN_PATH, Reply.json({"access_token": "ya29.poll-token", "expires_in": 3600})
    )
    scripted_http.script(
        READ_PATH,
        _sheet(["name"], ["Ada"]),  # the Baseline
        _sheet(["name"], ["Ada"], ["Grace"]),  # Grace was appended
        _sheet(["name"], ["Ada"], ["Grace"]),  # nothing new
    )
    workflow_id = await publish_workflow(
        editor, graph([node("e", "test.echo")]), name="Sheet poller"
    )
    assert (await editor.post(f"{WORKFLOWS}/{workflow_id}/enable")).status_code == 200
    config = {
        "request": {
            "url": scripted_http.url(READ_PATH),
            "credential_id": created.json()["id"],
        },
        "items": ROWS_EXPR,
        "dedupe_key": "row",
        "interval_s": 300,
    }
    trigger = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "poll", "config": config}
    )
    assert trigger.status_code == 201, trigger.text

    await _round(engine_harness, db, START)
    assert await _poll_runs(db, workflow_id) == []

    await _round(engine_harness, db, START + FIVE_MIN)
    runs = await _poll_runs(db, workflow_id)
    assert len(runs) == 1
    # The header is row 1, so Grace is row 3.
    assert runs[0]["trigger_payload"]["key"] == 3
    assert runs[0]["trigger_payload"]["item"]["values"] == ["Grace"]

    await _round(engine_harness, db, START + 2 * FIVE_MIN)
    assert len(await _poll_runs(db, workflow_id)) == 1

    requests = scripted_http.requests(READ_PATH)
    assert requests[0].headers["authorization"] == "Bearer ya29.poll-token"
    # The Trigger's first exchange is kept: the three polls share one token.
    assert len(scripted_http.requests(TOKEN_PATH)) == 1
