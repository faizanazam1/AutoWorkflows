"""The Slack Node (ticket 02, spec "Node types", "Outbound integrations" and "Secrets").

Each test stores a Slack webhook credential through the API, publishes a one-node Workflow whose
Slack Node names it, runs it on the engine harness and reads the results back through the API.
Slack is the scripted HTTP server: the webhook URL points at it, so the request the webhook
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
# The webhook segments and token are distinctive, so a search of API text can find them.
WEBHOOK_PATH = "/services/T0123ABC/B0456DEF/slacktokenXYZ"
TOKEN = "slacktokenXYZ"
ONE_ATTEMPT = {"max_attempts": 1, "base_delay_s": 1, "max_delay_s": 1}
BLOCKS = [{"type": "section", "text": {"type": "mrkdwn", "text": "*Ada* finished"}}]


@pytest.fixture(autouse=True)
def scripted_slack(monkeypatch: pytest.MonkeyPatch, scripted_http: ScriptedHttpServer) -> None:
    """The scripted server stands in for hooks.slack.com. Its origin is accepted as a Slack
    webhook origin (domain/credentials.py), and the test policy lets the guard reach it."""
    origin = scripted_http.url("")
    monkeypatch.setattr(
        credential_rules,
        "SLACK_WEBHOOK_ORIGINS",
        (*credential_rules.SLACK_WEBHOOK_ORIGINS, origin),
    )


async def _credential(client: AsyncClient, kind: str, secret: dict[str, str]) -> str:
    response = await client.post(
        CREDENTIALS, json={"name": f"{kind}-{uuid.uuid4().hex[:6]}", "kind": kind, "secret": secret}
    )
    assert response.status_code == 201, response.text
    credential_id: str = response.json()["id"]
    return credential_id


async def _webhook(client: AsyncClient, scripted_http: ScriptedHttpServer) -> str:
    return await _credential(client, "slack_webhook", {"url": scripted_http.url(WEBHOOK_PATH)})


@pytest_asyncio.fixture(loop_scope="function")
async def owner(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws: CreatedWorkspace = await workspace_factory.create()
    return await as_workspace(ws.id, "owner")


def _slack(credential_id: str, key: str = "slack", **config: Any) -> dict[str, Any]:
    spec = node(
        key,
        "slack",
        credential_id=credential_id,
        text=config.pop("text", "Run for {{ trigger.name }} finished"),
        **config,
    )
    spec["retry"] = dict(ONE_ATTEMPT)
    return spec


async def _run(
    client: AsyncClient,
    engine_harness: EngineHarness,
    spec_list: list[dict[str, Any]],
    edges: list[dict[str, Any]] | None = None,
    payload: dict[str, Any] | None = None,
) -> tuple[str, dict[str, dict[str, Any]]]:
    workflow_id = await publish_workflow(client, graph(spec_list, edges))
    started = await client.post(
        f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": payload or {"name": "Ada"}}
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


async def test_the_message_is_posted_to_the_credential_url_and_ok_is_the_output(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("ok"))

    _run_id, steps = await _run(owner, engine_harness, [_slack(webhook)])

    assert steps["slack"]["status"] == "succeeded", steps
    assert steps["slack"]["output"] == {"ok": True}
    [post] = _posts(scripted_http)
    assert post.method == "POST"
    assert post.target == WEBHOOK_PATH
    assert post.headers["content-type"] == "application/json"
    assert _body(post.body) == {"text": "Run for Ada finished"}


async def test_blocks_given_as_a_json_array_are_sent_as_block_kit(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("ok"))

    # A whole-value Template keeps the array's type.
    _run_id, steps = await _run(
        owner,
        engine_harness,
        [_slack(webhook, blocks="{{ trigger.blocks }}")],
        payload={"name": "Ada", "blocks": BLOCKS},
    )

    assert steps["slack"]["status"] == "succeeded", steps
    [post] = _posts(scripted_http)
    assert _body(post.body) == {"text": "Run for Ada finished", "blocks": BLOCKS}


@pytest.mark.parametrize(
    "blocks",
    ["{{ trigger.name }}", "{{ trigger.object }}", "{{ trigger.name }}-text"],
)
async def test_blocks_that_are_not_a_json_array_fail_before_any_post(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    blocks: str,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("ok"))

    _run_id, steps = await _run(
        owner,
        engine_harness,
        [_slack(webhook, blocks=blocks)],
        payload={"name": "Ada", "object": {"type": "section"}},
    )

    assert steps["slack"]["status"] == "failed"
    assert steps["slack"]["error"]["error_class"] == "slack_invalid_blocks"
    assert steps["slack"]["attempt"] == 1
    assert _posts(scripted_http) == []


async def test_the_payload_carries_only_text_when_no_blocks_are_given(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("ok"))

    _run_id, steps = await _run(owner, engine_harness, [_slack(webhook)])

    assert steps["slack"]["status"] == "succeeded"
    [post] = _posts(scripted_http)
    assert set(_body(post.body)) == {"text"}


async def test_the_webhook_url_and_token_never_appear_in_anything_the_api_shows(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("channel_is_archived", status=410))

    run_id, steps = await _run(owner, engine_harness, [_slack(webhook)])

    assert steps["slack"]["status"] == "failed"
    text = await _api_text(owner, run_id)
    assert TOKEN not in text
    assert "T0123ABC" not in text
    assert scripted_http.url("") not in text
    assert "/services/" not in text


async def test_a_successful_run_does_not_show_the_webhook_either(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("ok"))

    run_id, _steps_ = await _run(owner, engine_harness, [_slack(webhook)])

    text = await _api_text(owner, run_id)
    assert TOKEN not in text
    assert "/services/" not in text


async def test_a_slack_url_must_be_a_slack_webhook(owner: AsyncClient) -> None:
    refused = await owner.post(
        CREDENTIALS,
        json={
            "name": "hook",
            "kind": "slack_webhook",
            "secret": {"url": "https://evil.example/services/T0123ABC/B0456DEF/slacktokenXYZ"},
        },
    )
    refused_path = await owner.post(
        CREDENTIALS,
        json={
            "name": "hook-2",
            "kind": "slack_webhook",
            "secret": {"url": "https://hooks.slack.com/services/T0123ABC/B0456DEF/slack-token"},
        },
    )
    accepted = await owner.post(
        CREDENTIALS,
        json={
            "name": "hook-3",
            "kind": "slack_webhook",
            "secret": {"url": "https://hooks.slack.com/services/T0123ABC/B0456DEF/slacktokenXYZ"},
        },
    )

    assert refused.status_code == 422
    assert "evil.example" not in refused.text
    assert refused_path.status_code == 422
    assert accepted.status_code == 201


# ---- the credential must be a Slack webhook ---------------------------------------------------


async def test_a_credential_of_another_kind_is_refused_before_any_post(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bearer = await _credential(owner, "bearer", {"token": "tok-abcdef"})

    _run_id, steps = await _run(owner, engine_harness, [_slack(bearer)])

    assert steps["slack"]["status"] == "failed"
    assert steps["slack"]["error"]["error_class"] == "credential_kind_mismatch"
    assert steps["slack"]["attempt"] == 1
    assert _posts(scripted_http) == []


async def test_a_discord_credential_is_refused_by_the_slack_node(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    discord = await _credential(
        owner,
        "discord_webhook",
        {"url": "https://discord.com/api/webhooks/987654321012345678/Qm7xZ-discordtoken"},
    )

    _run_id, steps = await _run(owner, engine_harness, [_slack(discord)])

    assert steps["slack"]["error"]["error_class"] == "credential_kind_mismatch"
    assert _posts(scripted_http) == []


async def test_a_missing_credential_is_fatal(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    _run_id, steps = await _run(owner, engine_harness, [_slack(str(uuid.uuid4()))])

    assert steps["slack"]["error"]["error_class"] == "missing_credential"
    assert _posts(scripted_http) == []


# ---- provider errors (spec "Retries and error classification") -------------------------------


async def test_a_429_waits_for_the_retry_after_header(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(
        WEBHOOK_PATH,
        Reply(status=429, headers={"Retry-After": "120"}, body=b"rate limited"),
        Reply.text("ok"),
    )
    spec = _slack(webhook)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 300}

    run_id, steps = await _run(owner, engine_harness, [spec])
    assert steps["slack"]["status"] == "queued", steps

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()
    assert (await _steps(owner, run_id))["slack"]["status"] == "queued"
    assert len(_posts(scripted_http)) == 1

    db.advance_time(timedelta(seconds=120))
    await engine_harness.run_until_idle()
    final = (await _steps(owner, run_id))["slack"]
    assert final["status"] == "succeeded"
    assert final["output"] == {"ok": True}
    assert len(_posts(scripted_http)) == 2


async def test_a_server_error_from_slack_is_retried(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("unavailable", status=503), Reply.text("ok"))
    spec = _slack(webhook)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 1}

    run_id, _ = await _run(owner, engine_harness, [spec])
    db.advance_time(timedelta(minutes=1))
    await engine_harness.run_until_idle()

    step = (await _steps(owner, run_id))["slack"]
    assert step["status"] == "succeeded"
    assert step["attempt"] == 2


async def test_a_removed_webhook_is_fatal_and_not_retried(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("no_service", status=404))
    spec = _slack(webhook)
    spec["retry"] = {"max_attempts": 4, "base_delay_s": 1, "max_delay_s": 1}

    _run_id, steps = await _run(owner, engine_harness, [spec])

    assert steps["slack"]["status"] == "failed"
    assert steps["slack"]["error"]["error_class"] == "slack_webhook_not_found"
    assert steps["slack"]["attempt"] == 1
    assert len(_posts(scripted_http)) == 1


async def test_an_archived_channel_is_fatal_and_not_retried(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("channel_is_archived", status=410))
    spec = _slack(webhook)
    spec["retry"] = {"max_attempts": 4, "base_delay_s": 1, "max_delay_s": 1}

    _run_id, steps = await _run(owner, engine_harness, [spec])

    assert steps["slack"]["error"]["error_class"] == "slack_webhook_gone"
    assert steps["slack"]["attempt"] == 1
    assert len(_posts(scripted_http)) == 1


async def test_a_400_names_the_slack_error_and_is_fatal(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("invalid_payload", status=400))
    spec = _slack(webhook)
    spec["retry"] = {"max_attempts": 4, "base_delay_s": 1, "max_delay_s": 1}

    _run_id, steps = await _run(owner, engine_harness, [spec])

    error = steps["slack"]["error"]
    assert error["error_class"] == "slack_invalid_payload"
    assert "invalid_payload" in error["message"]
    assert steps["slack"]["attempt"] == 1
    assert len(_posts(scripted_http)) == 1


async def test_a_400_with_text_that_is_not_an_error_string_shows_only_the_status(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, _html_reply(400))

    _run_id, steps = await _run(owner, engine_harness, [_slack(webhook)])

    assert steps["slack"]["error"]["error_class"] == "slack_http_400"
    assert "<html>" not in json.dumps(steps["slack"]["error"])


def _html_reply(status: int) -> Reply:
    return Reply(status=status, headers={"Content-Type": "text/html"}, body=b"<html>bad</html>")


# ---- side effects: a Replay never posts twice ------------------------------------------------


async def test_a_replay_from_the_slack_step_reuses_the_recorded_post(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("ok"))
    scripted_http.script("/flaky", Reply.text("down", status=500), Reply.json({"ok": 1}))
    flaky = node("after", "http", method="GET", url=scripted_http.url("/flaky"))
    flaky["retry"] = dict(ONE_ATTEMPT)
    workflow_id = await publish_workflow(
        owner,
        graph([_slack(webhook), flaky], [edge("e_sa", "slack", "after")]),
    )
    started = await owner.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {"name": "Ada"}})
    run_id = started.json()["id"]
    await engine_harness.run_until_idle()
    assert (await owner.get(f"{RUNS}/{run_id}")).json()["status"] == "failed"
    assert len(_posts(scripted_http)) == 1

    replay = await owner.post(f"{RUNS}/{run_id}/replay", json={"from_node_key": "slack"})
    assert replay.status_code == 201, replay.text
    await engine_harness.run_until_idle()

    steps = await _steps(owner, replay.json()["id"])
    assert steps["slack"]["status"] == "succeeded"
    # The Step ran again (it is not a copy of the failed Run's Step), and it posted nothing.
    assert steps["slack"]["reused_from_step_id"] is None
    assert steps["slack"]["output"] == {"ok": True}
    assert steps["after"]["status"] == "succeeded"
    assert len(_posts(scripted_http)) == 1


# ---- rate limit: 60 posts a minute per Workspace (one bucket for every Slack webhook) ---------


async def test_slack_posts_are_limited_to_sixty_a_minute_per_workspace(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    webhook = await _webhook(owner, scripted_http)
    scripted_http.script(WEBHOOK_PATH, Reply.text("ok"))
    keys = [f"s{i:02d}" for i in range(61)]
    run_id = await _start(owner, [_slack(webhook, key=key) for key in keys])

    await engine_harness.run_until_idle()

    steps = await _steps(owner, run_id)
    assert [steps[key]["status"] for key in keys].count("succeeded") == 60
    assert [steps[key]["status"] for key in keys].count("queued") == 1
    assert len(_posts(scripted_http)) == 60

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()

    steps = await _steps(owner, run_id)
    assert all(steps[key]["status"] == "succeeded" for key in keys)
    assert len(_posts(scripted_http)) == 61


async def _start(client: AsyncClient, specs: list[dict[str, Any]]) -> str:
    workflow_id = await publish_workflow(client, graph(specs))
    started = await client.post(
        f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {"name": "Ada"}}
    )
    assert started.status_code == 201, started.text
    run_id: str = started.json()["id"]
    return run_id


# ---- the catalog ------------------------------------------------------------------------------


async def test_the_slack_node_is_in_the_node_catalog(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    response = await client.get("/api/v1/node-types")

    assert response.status_code == 200, response.text
    items = {(item["type"], item["type_version"]): item for item in response.json()}
    slack_item = items[("slack", 1)]
    assert slack_item["ports"] == ["main"]
    assert slack_item["expression_fields"] == []
    schema = slack_item["config_schema"]
    assert {"credential_id", "text", "blocks"} <= set(schema["properties"])
    assert {"credential_id", "text"} <= set(schema["required"])
    assert "blocks" not in schema["required"]
