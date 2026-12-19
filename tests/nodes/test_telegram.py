"""The Telegram Node (ticket 03, spec "Node types", "Outbound integrations" and "Secrets").

Each test stores a telegram_bot credential through the API, publishes a one-node Workflow whose
Telegram Node names it, runs it on the engine harness and reads the results back through the API.
The Bot API is the scripted HTTP server: TELEGRAM_API_BASE points at it, so the request the server
receives is the one the tests assert on.
"""

import json
import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import quote

import pytest
import pytest_asyncio
from httpx import AsyncClient

import autoworkflows.nodes.telegram as telegram_node
from autoworkflows.domain.credentials import secret_values
from autoworkflows.engine.redaction import REDACTED, Redactor
from tests.harness.auth import AsWorkspace, CreatedWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import Reply, ScriptedHttpServer
from tests.harness.workflows import edge, graph, node, publish_workflow

CREDENTIALS = "/api/v1/credentials"
WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
# The token is distinctive, so a search of API text can find it. It is also the path the Bot API
# puts it in, so the scripted server sees it in the request target.
TOKEN = "123456789:AAFakeTokenForTestsOnly_0123456789"
SEND_PATH = f"/bot{TOKEN}/sendMessage"
ONE_ATTEMPT = {"max_attempts": 1, "base_delay_s": 1, "max_delay_s": 1}
GROUP_CHAT = "-1001234567890"


@pytest.fixture(autouse=True)
def scripted_telegram(monkeypatch: pytest.MonkeyPatch, scripted_http: ScriptedHttpServer) -> None:
    """The scripted server stands in for api.telegram.org (the module constant is the seam)."""
    monkeypatch.setattr(telegram_node, "TELEGRAM_API_BASE", scripted_http.url(""))


async def _credential(client: AsyncClient, kind: str, secret: dict[str, str]) -> str:
    response = await client.post(
        CREDENTIALS, json={"name": f"{kind}-{uuid.uuid4().hex[:6]}", "kind": kind, "secret": secret}
    )
    assert response.status_code == 201, response.text
    credential_id: str = response.json()["id"]
    return credential_id


async def _bot(client: AsyncClient) -> str:
    return await _credential(client, "telegram_bot", {"token": TOKEN})


@pytest_asyncio.fixture(loop_scope="function")
async def owner(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws: CreatedWorkspace = await workspace_factory.create()
    return await as_workspace(ws.id, "owner")


def _telegram(credential_id: str, key: str = "telegram", **config: Any) -> dict[str, Any]:
    spec = node(
        key,
        "telegram",
        credential_id=credential_id,
        chat_id=config.pop("chat_id", GROUP_CHAT),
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
) -> tuple[str, dict[str, dict[str, Any]]]:
    run_id = await _start(client, spec_list, edges)
    await engine_harness.run_until_idle()
    return run_id, await _steps(client, run_id)


async def _start(
    client: AsyncClient,
    spec_list: list[dict[str, Any]],
    edges: list[dict[str, Any]] | None = None,
) -> str:
    workflow_id = await publish_workflow(client, graph(spec_list, edges))
    started = await client.post(
        f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {"name": "Ada"}}
    )
    assert started.status_code == 201, started.text
    run_id: str = started.json()["id"]
    return run_id


async def _steps(client: AsyncClient, run_id: str) -> dict[str, dict[str, Any]]:
    response = await client.get(f"{RUNS}/{run_id}/steps")
    assert response.status_code == 200, response.text
    return {step["node_key"]: step for step in response.json()["items"]}


def _sends(scripted_http: ScriptedHttpServer) -> list[Any]:
    return scripted_http.requests(SEND_PATH)


def _body(raw: bytes) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(raw)
    return value


def _json_reply(value: Any, status: int = 200, headers: dict[str, str] | None = None) -> Reply:
    return Reply(
        status=status,
        headers={"Content-Type": "application/json", **(headers or {})},
        body=json.dumps(value).encode(),
    )


def _ok(message_id: int = 17, chat_id: int = int(GROUP_CHAT)) -> Reply:
    return _json_reply(
        {
            "ok": True,
            "result": {
                "message_id": message_id,
                "chat": {"id": chat_id, "type": "supergroup"},
                "text": "Run for Ada finished",
            },
        }
    )


def _error(status: int, description: str, parameters: dict[str, Any] | None = None) -> Reply:
    body: dict[str, Any] = {"ok": False, "error_code": status, "description": description}
    if parameters is not None:
        body["parameters"] = parameters
    return _json_reply(body, status)


async def _api_text(client: AsyncClient, run_id: str) -> str:
    """Every text the API shows for the Run: the Run, its Steps, Attempts and events."""
    parts = [(await client.get(f"{RUNS}/{run_id}")).text]
    parts.append((await client.get(f"{RUNS}/{run_id}/steps")).text)
    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    for step in steps:
        parts.append((await client.get(f"{RUNS}/{run_id}/steps/{step['id']}/attempts")).text)
    parts.append((await client.get(f"{RUNS}/{run_id}/events", params={"limit": 100})).text)
    return "\n".join(parts)


# ---- sending ---------------------------------------------------------------------------------


async def test_the_message_is_sent_to_the_bot_and_its_ids_are_the_output(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(SEND_PATH, _ok(message_id=1001))

    _run_id, steps = await _run(owner, engine_harness, [_telegram(bot)])

    assert steps["telegram"]["status"] == "succeeded", steps
    assert steps["telegram"]["output"] == {"message_id": 1001, "chat_id": int(GROUP_CHAT)}
    [send] = _sends(scripted_http)
    assert send.method == "POST"
    assert send.target == SEND_PATH
    assert send.headers["content-type"] == "application/json"
    assert _body(send.body) == {"chat_id": int(GROUP_CHAT), "text": "Run for Ada finished"}


async def test_a_numeric_chat_id_is_sent_as_a_number(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(SEND_PATH, _ok(chat_id=42))

    await _run(owner, engine_harness, [_telegram(bot, chat_id="42")])

    [send] = _sends(scripted_http)
    assert _body(send.body)["chat_id"] == 42
    assert isinstance(_body(send.body)["chat_id"], int)


async def test_a_channel_username_is_sent_as_a_string(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(SEND_PATH, _ok())

    await _run(owner, engine_harness, [_telegram(bot, chat_id="@autoworkflows_news")])

    [send] = _sends(scripted_http)
    assert _body(send.body)["chat_id"] == "@autoworkflows_news"


async def test_parse_mode_and_silent_delivery_are_sent_when_configured(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(SEND_PATH, _ok())

    await _run(
        owner, engine_harness, [_telegram(bot, parse_mode="HTML", disable_notification=True)]
    )

    [send] = _sends(scripted_http)
    assert _body(send.body) == {
        "chat_id": int(GROUP_CHAT),
        "text": "Run for Ada finished",
        "parse_mode": "HTML",
        "disable_notification": True,
    }


# ---- the credential must be a Telegram bot token ---------------------------------------------


async def test_the_token_is_refused_for_another_kind_before_any_send(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bearer = await _credential(owner, "bearer", {"token": "tok-abcdef"})

    _run_id, steps = await _run(owner, engine_harness, [_telegram(bearer)])

    assert steps["telegram"]["status"] == "failed"
    assert steps["telegram"]["error"]["error_class"] == "credential_kind_mismatch"
    assert steps["telegram"]["attempt"] == 1
    assert _sends(scripted_http) == []


async def test_a_missing_credential_is_fatal(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    _run_id, steps = await _run(owner, engine_harness, [_telegram(str(uuid.uuid4()))])

    assert steps["telegram"]["error"]["error_class"] == "missing_credential"
    assert _sends(scripted_http) == []


# ---- the token never reaches anything the API shows ------------------------------------------


async def test_the_token_never_appears_in_anything_the_api_shows(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    # The description here does not echo the token, but the URL carries it in the request target.
    scripted_http.script(SEND_PATH, _error(403, "Forbidden: bot was blocked by the user"))

    run_id, steps = await _run(owner, engine_harness, [_telegram(bot)])

    assert steps["telegram"]["status"] == "failed"
    text = await _api_text(owner, run_id)
    assert TOKEN not in text
    assert quote(TOKEN, safe="") not in text
    assert "/bot" not in text


async def test_a_successful_run_does_not_show_the_token_either(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(SEND_PATH, _ok())

    run_id, _ = await _run(owner, engine_harness, [_telegram(bot)])

    text = await _api_text(owner, run_id)
    assert TOKEN not in text
    assert "/bot" not in text


def test_a_transport_error_that_carries_the_request_url_is_scrubbed() -> None:
    """The guard's transport messages name only the host, but any message that repeats the Bot
    API URL (the token sits in its path) must lose the token, in raw and URL-encoded form."""
    redactor = Redactor()
    redactor.register(secret_values("telegram_bot", {"token": TOKEN}))
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    message = f"request to {url} failed: connect_reset; retry {quote(url, safe='')}"

    scrubbed = redactor.scrub_text(message)

    assert TOKEN not in scrubbed
    assert quote(TOKEN, safe="") not in scrubbed
    assert scrubbed.count(REDACTED) == 2


# ---- provider errors (spec "Retries and error classification") -------------------------------


async def test_a_429_waits_for_the_retry_after_in_the_parameters(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(
        SEND_PATH,
        # parameters.retry_after (120 s) wins over the header's 1 s.
        _json_reply(
            {
                "ok": False,
                "error_code": 429,
                "description": "Too Many Requests: retry after 120",
                "parameters": {"retry_after": 120},
            },
            429,
            {"Retry-After": "1"},
        ),
        _ok(message_id=2),
    )
    spec = _telegram(bot)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 300}

    run_id, steps = await _run(owner, engine_harness, [spec])
    assert steps["telegram"]["status"] == "queued", steps

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()
    assert (await _steps(owner, run_id))["telegram"]["status"] == "queued"
    assert len(_sends(scripted_http)) == 1

    db.advance_time(timedelta(seconds=120))
    await engine_harness.run_until_idle()
    final = (await _steps(owner, run_id))["telegram"]
    assert final["status"] == "succeeded"
    assert final["output"] == {"message_id": 2, "chat_id": int(GROUP_CHAT)}
    assert len(_sends(scripted_http)) == 2


async def test_a_429_without_parameters_waits_for_the_retry_after_header(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(
        SEND_PATH,
        Reply(status=429, headers={"Retry-After": "30"}),
        _ok(message_id=3),
    )
    spec = _telegram(bot)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 300}

    run_id, _ = await _run(owner, engine_harness, [spec])
    db.advance_time(timedelta(seconds=10))
    await engine_harness.run_until_idle()
    assert (await _steps(owner, run_id))["telegram"]["status"] == "queued"

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()
    assert (await _steps(owner, run_id))["telegram"]["status"] == "succeeded"


async def test_a_server_error_from_telegram_is_retried(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(SEND_PATH, Reply.text("unavailable", status=503), _ok(message_id=4))
    spec = _telegram(bot)
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 1}

    run_id, _ = await _run(owner, engine_harness, [spec])
    db.advance_time(timedelta(minutes=1))
    await engine_harness.run_until_idle()

    step = (await _steps(owner, run_id))["telegram"]
    assert step["status"] == "succeeded"
    assert step["attempt"] == 2


async def test_an_unauthorized_token_is_fatal_and_not_retried(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(SEND_PATH, _error(401, "Unauthorized"))
    spec = _telegram(bot)
    spec["retry"] = {"max_attempts": 4, "base_delay_s": 1, "max_delay_s": 1}

    _run_id, steps = await _run(owner, engine_harness, [spec])

    assert steps["telegram"]["status"] == "failed"
    assert steps["telegram"]["error"]["error_class"] == "telegram_unauthorized"
    assert steps["telegram"]["attempt"] == 1
    assert len(_sends(scripted_http)) == 1


async def test_a_forbidden_send_is_fatal_with_telegrams_description(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(SEND_PATH, _error(403, "Forbidden: bot is not a member of the chat"))
    spec = _telegram(bot)
    spec["retry"] = {"max_attempts": 4, "base_delay_s": 1, "max_delay_s": 1}

    _run_id, steps = await _run(owner, engine_harness, [spec])

    assert steps["telegram"]["error"]["error_class"] == "telegram_http_403"
    assert "bot is not a member of the chat" in steps["telegram"]["error"]["message"]
    assert steps["telegram"]["attempt"] == 1
    assert len(_sends(scripted_http)) == 1


async def test_a_bad_request_is_fatal_with_telegrams_description(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(SEND_PATH, _error(400, "Bad Request: chat not found"))
    spec = _telegram(bot)
    spec["retry"] = {"max_attempts": 4, "base_delay_s": 1, "max_delay_s": 1}

    _run_id, steps = await _run(owner, engine_harness, [spec])

    assert steps["telegram"]["error"]["error_class"] == "telegram_http_400"
    assert "chat not found" in steps["telegram"]["error"]["message"]
    assert steps["telegram"]["attempt"] == 1


# ---- pacing: 30 a minute per Workspace -------------------------------------------------------


async def test_telegram_sends_are_limited_to_thirty_a_minute_per_workspace(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(SEND_PATH, _ok())
    keys = [f"t{i:02d}" for i in range(31)]
    run_id = await _start(owner, [_telegram(bot, key=key) for key in keys])

    await engine_harness.run_until_idle()

    steps = await _steps(owner, run_id)
    assert [steps[key]["status"] for key in keys].count("succeeded") == 30
    assert [steps[key]["status"] for key in keys].count("queued") == 1
    assert len(_sends(scripted_http)) == 30

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()

    steps = await _steps(owner, run_id)
    assert all(steps[key]["status"] == "succeeded" for key in keys)
    assert len(_sends(scripted_http)) == 31


# ---- side effects: a Replay never sends twice ------------------------------------------------


async def test_a_replay_from_the_telegram_step_reuses_the_recorded_send(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    bot = await _bot(owner)
    scripted_http.script(SEND_PATH, _ok(message_id=555))
    scripted_http.script("/flaky", Reply.text("down", status=500), _json_reply({"ok": 1}))
    flaky = node("after", "http", method="GET", url=scripted_http.url("/flaky"))
    flaky["retry"] = dict(ONE_ATTEMPT)
    workflow_id = await publish_workflow(
        owner,
        graph([_telegram(bot), flaky], [edge("e_ta", "telegram", "after")]),
    )
    started = await owner.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {"name": "Ada"}})
    run_id = started.json()["id"]
    await engine_harness.run_until_idle()
    assert (await owner.get(f"{RUNS}/{run_id}")).json()["status"] == "failed"
    assert len(_sends(scripted_http)) == 1

    replay = await owner.post(f"{RUNS}/{run_id}/replay", json={"from_node_key": "telegram"})
    assert replay.status_code == 201, replay.text
    await engine_harness.run_until_idle()

    steps = await _steps(owner, replay.json()["id"])
    assert steps["telegram"]["status"] == "succeeded"
    assert steps["telegram"]["reused_from_step_id"] is None
    assert steps["telegram"]["output"] == {"message_id": 555, "chat_id": int(GROUP_CHAT)}
    assert steps["after"]["status"] == "succeeded"
    assert len(_sends(scripted_http)) == 1


# ---- the catalog ------------------------------------------------------------------------------


async def test_the_telegram_node_is_in_the_node_catalog(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    response = await client.get("/api/v1/node-types")

    assert response.status_code == 200, response.text
    items = {(item["type"], item["type_version"]): item for item in response.json()}
    telegram_item = items[("telegram", 1)]
    assert telegram_item["ports"] == ["main"]
    assert telegram_item["expression_fields"] == []
    schema = telegram_item["config_schema"]
    assert {"credential_id", "chat_id", "text", "parse_mode", "disable_notification"} <= set(
        schema["properties"]
    )
    assert {"credential_id", "chat_id", "text"} <= set(schema["required"])
