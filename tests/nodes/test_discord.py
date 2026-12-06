"""The Discord Node (ticket 40, spec "Node types", "Outbound integrations" and "Secrets").

Each test stores a Discord webhook credential through the API, publishes a one-node Workflow whose
Discord Node names it, runs it on the engine harness and reads the results back through the API.
Discord is the scripted HTTP server: the webhook URL points at it, so the request the webhook
receives is the one the tests assert on.
"""

import json
import uuid
from datetime import timedelta
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient

import autoworkflows.domain.credentials as credential_rules
from tests.harness.auth import AsWorkspace, CreatedWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import Reply, ScriptedHttpServer
from tests.harness.workflows import edge, graph, node, publish_workflow

CREDENTIALS = "/api/v1/credentials"
WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
# The webhook id and token are distinctive, so a search of API text can find them.
WEBHOOK_PATH = "/api/webhooks/987654321012345678/Qm7xZ-discordtoken"
TOKEN = "Qm7xZ-discordtoken"
WEBHOOK_ID = "987654321012345678"
ONE_ATTEMPT = {"max_attempts": 1, "base_delay_s": 1, "max_delay_s": 1}


@pytest.fixture(autouse=True)
def scripted_discord(monkeypatch: pytest.MonkeyPatch, scripted_http: ScriptedHttpServer) -> None:
    """The scripted server stands in for discord.com. Its origin is accepted as a Discord
    webhook origin (domain/credentials.py), and the test policy lets the guard reach it."""
    origin = scripted_http.url("")
    monkeypatch.setattr(
        credential_rules,
        "DISCORD_WEBHOOK_ORIGINS",
        (*credential_rules.DISCORD_WEBHOOK_ORIGINS, origin),
    )


async def _credential(client: AsyncClient, kind: str, secret: dict[str, str]) -> str:
    response = await client.post(
        CREDENTIALS, json={"name": f"{kind}-{uuid.uuid4().hex[:6]}", "kind": kind, "secret": secret}
    )
    assert response.status_code == 201, response.text
    credential_id: str = response.json()["id"]
    return credential_id


async def _webhook(client: AsyncClient, scripted_http: ScriptedHttpServer) -> str:
    return await _credential(client, "discord_webhook", {"url": scripted_http.url(WEBHOOK_PATH)})


@pytest_asyncio.fixture(loop_scope="function")
async def owner(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws: CreatedWorkspace = await workspace_factory.create()
    return await as_workspace(ws.id, "owner")


def _discord(credential_id: str, key: str = "discord", **config: Any) -> dict[str, Any]:
    spec = node(
        key,
        "discord",
        credential_id=credential_id,
        content=config.pop("content", "Run for {{ trigger.name }} finished"),
        **config,
    )
    spec["retry"] = dict(ONE_ATTEMPT)
    return spec


async def _run(
    client: AsyncClient,
    engine_harness: EngineHarness,
    spec_list: list[dict[str, Any]],
    edges: list[dict[str, Any]] | None = None,
) -> tuple[str, dict[str, dict[str, Any]]]:
    workflow_id = await publish_workflow(client, graph(spec_list, edges))
    started = await client.post(
        f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {"name": "Ada"}}
    )
    assert started.status_code == 201, started.text
    run_id: str = started.json()["id"]
    await engine_harness.run_until_idle()
    return run_id, await _steps(client, run_id)


async def _steps(client: AsyncClient, run_id: str) -> dict[str, dict[str, Any]]:
    response = await client.get(f"{RUNS}/{run_id}/steps")
    assert response.status_code == 200, response.text
    return {step["node_key"]: step for step in response.json()["items"]}


def _posts(scripted_http: ScriptedHttpServer) -> list[Any]:
    return scripted_http.requests(WEBHOOK_PATH)


def _body(raw: bytes) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(raw)
    return value


def _json_reply(value: Any, status: int = 200, headers: dict[str, str] | None = None) -> Reply:
    return Reply(
        status=status,
        headers={"Content-Type": "application/json", **(headers or {})},
        body=json.dumps(value).encode(),
    )


async def _api_text(client: AsyncClient, run_id: str) -> str:
    """Every text the API shows for the Run: the Run, its Steps, Attempts and events."""
    parts = [(await client.get(f"{RUNS}/{run_id}")).text]
    parts.append((await client.get(f"{RUNS}/{run_id}/steps")).text)
    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    for step in steps:
        parts.append((await client.get(f"{RUNS}/{run_id}/steps/{step['id']}/attempts")).text)
    parts.append((await client.get(f"{RUNS}/{run_id}/events", params={"limit": 100})).text)
    return "\n".join(parts)


# ---- posting ---------------------------------------------------------------------------------


async def test_the_message_is_posted_to_the_credential_url_and_its_id_is_the_output(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, _json_reply({"id": "1000", "content": "x"}))

    _run_id, steps = await _run(owner, engine_harness, [_discord(webhook)])

    assert steps["discord"]["status"] == "succeeded", steps
    assert steps["discord"]["output"] == {"message_id": "1000"}
    [post] = _posts(scripted_http)
    assert post.method == "POST"
    assert post.target == f"{WEBHOOK_PATH}?wait=true"
    assert post.headers["content-type"] == "application/json"
    assert _body(post.body) == {"content": "Run for Ada finished"}


async def test_a_username_is_sent_when_configured(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, _json_reply({"id": "1"}))

    await _run(owner, engine_harness, [_discord(webhook, username="Workflow Bot")])

    [post] = _posts(scripted_http)
    assert _body(post.body) == {"content": "Run for Ada finished", "username": "Workflow Bot"}


async def test_the_webhook_url_and_token_never_appear_in_anything_the_api_shows(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("gone", status=404))

    run_id, steps = await _run(owner, engine_harness, [_discord(webhook)])

    assert steps["discord"]["status"] == "failed"
    text = await _api_text(owner, run_id)
    assert TOKEN not in text
    assert WEBHOOK_ID not in text
    assert scripted_http.url("") not in text
    assert "/api/webhooks/" not in text


async def test_a_successful_run_does_not_show_the_webhook_either(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, _json_reply({"id": "7"}))

    run_id, _steps_ = await _run(owner, engine_harness, [_discord(webhook)])

    text = await _api_text(owner, run_id)
    assert TOKEN not in text
    assert "/api/webhooks/" not in text


# ---- the credential must be a Discord webhook -------------------------------------------------


async def test_a_credential_of_another_kind_is_refused_before_any_post(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bearer = await _credential(owner, "bearer", {"token": "tok-abcdef"})

    _run_id, steps = await _run(owner, engine_harness, [_discord(bearer)])

    assert steps["discord"]["status"] == "failed"
    assert steps["discord"]["error"]["error_class"] == "credential_kind_mismatch"
    assert steps["discord"]["attempt"] == 1
    assert _posts(scripted_http) == []


async def test_a_missing_credential_is_fatal(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    _run_id, steps = await _run(owner, engine_harness, [_discord(str(uuid.uuid4()))])

    assert steps["discord"]["error"]["error_class"] == "missing_credential"
    assert _posts(scripted_http) == []


# ---- provider errors (spec "Retries and error classification") -------------------------------


async def test_a_429_waits_for_the_retry_after_in_the_body(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(
        WEBHOOK_PATH,
        # The body's retry_after (120 s) wins over the header's 1 s.
        _json_reply({"message": "rate limited", "retry_after": 120.0}, 429, {"Retry-After": "1"}),
        _json_reply({"id": "2"}),
    )
    spec = _discord(webhook)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 300}

    run_id, steps = await _run(owner, engine_harness, [spec])
    assert steps["discord"]["status"] == "queued", steps

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()
    assert (await _steps(owner, run_id))["discord"]["status"] == "queued"
    assert len(_posts(scripted_http)) == 1

    db.advance_time(timedelta(seconds=120))
    await engine_harness.run_until_idle()
    final = (await _steps(owner, run_id))["discord"]
    assert final["status"] == "succeeded"
    assert final["output"] == {"message_id": "2"}
    assert len(_posts(scripted_http)) == 2


async def test_a_429_without_a_body_waits_for_the_retry_after_header(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(
        WEBHOOK_PATH,
        Reply(status=429, headers={"Retry-After": "30"}),
        _json_reply({"id": "3"}),
    )
    spec = _discord(webhook)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 300}

    run_id, _ = await _run(owner, engine_harness, [spec])
    db.advance_time(timedelta(seconds=10))
    await engine_harness.run_until_idle()
    assert (await _steps(owner, run_id))["discord"]["status"] == "queued"

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()
    assert (await _steps(owner, run_id))["discord"]["status"] == "succeeded"


async def test_a_server_error_from_discord_is_retried(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(
        WEBHOOK_PATH, Reply.text("unavailable", status=503), _json_reply({"id": "4"})
    )
    spec = _discord(webhook)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 1}

    run_id, _ = await _run(owner, engine_harness, [spec])
    db.advance_time(timedelta(minutes=1))
    await engine_harness.run_until_idle()

    step = (await _steps(owner, run_id))["discord"]
    assert step["status"] == "succeeded"
    assert step["attempt"] == 2


async def test_a_deleted_webhook_is_fatal_and_not_retried(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("Unknown Webhook", status=404))
    spec = _discord(webhook)
    spec["retry"] = {"max_attempts": 4, "base_delay_s": 1, "max_delay_s": 1}

    _run_id, steps = await _run(owner, engine_harness, [spec])

    assert steps["discord"]["status"] == "failed"
    assert steps["discord"]["error"]["error_class"] == "discord_webhook_not_found"
    assert steps["discord"]["attempt"] == 1
    assert len(_posts(scripted_http)) == 1


async def test_another_client_error_is_fatal(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, _json_reply({"message": "Invalid Form Body"}, 400))
    spec = _discord(webhook)
    spec["retry"] = {"max_attempts": 4, "base_delay_s": 1, "max_delay_s": 1}

    _run_id, steps = await _run(owner, engine_harness, [spec])

    assert steps["discord"]["error"]["error_class"] == "discord_http_400"
    assert steps["discord"]["attempt"] == 1


# ---- rate limit: 20 posts a minute per Workspace (spec "Quotas") -----------------------------


async def test_discord_posts_are_limited_to_twenty_a_minute_per_workspace(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, _json_reply({"id": "5"}))
    keys = [f"d{i:02d}" for i in range(21)]
    run_id = await _start(owner, [_discord(webhook, key=key) for key in keys])

    await engine_harness.run_until_idle()

    steps = await _steps(owner, run_id)
    assert [steps[key]["status"] for key in keys].count("succeeded") == 20
    assert [steps[key]["status"] for key in keys].count("queued") == 1
    assert len(_posts(scripted_http)) == 20

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()

    steps = await _steps(owner, run_id)
    assert all(steps[key]["status"] == "succeeded" for key in keys)
    assert len(_posts(scripted_http)) == 21


async def _start(client: AsyncClient, specs: list[dict[str, Any]]) -> str:
    workflow_id = await publish_workflow(client, graph(specs))
    started = await client.post(
        f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {"name": "Ada"}}
    )
    assert started.status_code == 201, started.text
    run_id: str = started.json()["id"]
    return run_id


# ---- side effects: a Replay never posts twice ------------------------------------------------


async def test_a_replay_from_the_discord_step_reuses_the_recorded_post(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, _json_reply({"id": "555"}))
    scripted_http.script("/flaky", Reply.text("down", status=500), _json_reply({"ok": 1}))
    flaky = node("after", "http", method="GET", url=scripted_http.url("/flaky"))
    flaky["retry"] = dict(ONE_ATTEMPT)
    workflow_id = await publish_workflow(
        owner,
        graph([_discord(webhook), flaky], [edge("e_da", "discord", "after")]),
    )
    started = await owner.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {"name": "Ada"}})
    run_id = started.json()["id"]
    await engine_harness.run_until_idle()
    assert (await owner.get(f"{RUNS}/{run_id}")).json()["status"] == "failed"
    assert len(_posts(scripted_http)) == 1

    replay = await owner.post(f"{RUNS}/{run_id}/replay", json={"from_node_key": "discord"})
    assert replay.status_code == 201, replay.text
    await engine_harness.run_until_idle()

    steps = await _steps(owner, replay.json()["id"])
    assert steps["discord"]["status"] == "succeeded"
    # The Step ran again (it is not a copy of the failed Run's Step), and it posted nothing.
    assert steps["discord"]["reused_from_step_id"] is None
    assert steps["discord"]["output"] == {"message_id": "555"}
    assert steps["after"]["status"] == "succeeded"
    assert len(_posts(scripted_http)) == 1


# ---- the catalog ------------------------------------------------------------------------------


async def test_the_discord_node_is_in_the_node_catalog(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    response = await client.get("/api/v1/node-types")

    assert response.status_code == 200, response.text
    items = {(item["type"], item["type_version"]): item for item in response.json()}
    discord_item = items[("discord", 1)]
    assert discord_item["ports"] == ["main"]
    assert discord_item["expression_fields"] == []
    schema = discord_item["config_schema"]
    assert {"credential_id", "content"} <= set(schema["properties"])
    assert "credential_id" in schema["required"]
