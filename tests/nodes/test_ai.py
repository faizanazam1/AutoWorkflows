"""The AI Node (ticket 04). Each test stores provider Credentials through the API, publishes a
Workflow whose AI Node names one, runs it on the engine harness and reads the results back.

The scripted server stands in for every provider. The provider base URLs are module constants, so
the fixture points them at the server; `openai_compatible` takes its base URL from its Credential.
No test reaches a real provider.
"""

import json
import uuid
from datetime import timedelta
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient

import autoworkflows.domain.ai_providers as ai_providers
from tests.harness.auth import AsWorkspace, CreatedWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import Reply, ScriptedHttpServer
from tests.harness.workflows import edge, graph, node, publish_workflow

CREDENTIALS = "/api/v1/credentials"
WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
NODE_TYPES = "/api/v1/node-types"
ONE_ATTEMPT = {"max_attempts": 1, "base_delay_s": 1, "max_delay_s": 1}
DEFAULT_MODEL = {"gemini": "gemini-3-pro"}

ANTHROPIC_KEY = "sk-ant-KEYVALUE-7781"
OPENAI_KEY = "sk-openai-KEYVALUE-7782"
GEMINI_KEY = "AIza-GEMINIKEY-7783"
COMPAT_KEY = "compat-KEYVALUE-7784"

ANTHROPIC_PATH = "/v1/messages"
OPENAI_PATH = "/v1/chat/completions"
GEMINI_PATH = "/v1beta/models/gemini-3-pro:generateContent"
COMPAT_PATH = "/compat/v1/chat/completions"


@pytest.fixture(autouse=True)
def scripted_providers(monkeypatch: pytest.MonkeyPatch, scripted_http: ScriptedHttpServer) -> None:
    """Every provider's base URL points at the scripted server."""
    origin = scripted_http.url("")
    monkeypatch.setattr(ai_providers, "ANTHROPIC_BASE_URL", origin)
    monkeypatch.setattr(ai_providers, "OPENAI_BASE_URL", origin + "/v1")
    monkeypatch.setattr(ai_providers, "GEMINI_BASE_URL", origin + "/v1beta")


@pytest_asyncio.fixture(loop_scope="function")
async def owner(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws: CreatedWorkspace = await workspace_factory.create()
    return await as_workspace(ws.id, "owner")


async def _credential(client: AsyncClient, kind: str, secret: dict[str, str]) -> str:
    response = await client.post(
        CREDENTIALS, json={"name": f"{kind}-{uuid.uuid4().hex[:6]}", "kind": kind, "secret": secret}
    )
    assert response.status_code == 201, response.text
    credential_id: str = response.json()["id"]
    return credential_id


def _ai(credential_id: str, provider: str, key: str = "ask", **config: Any) -> dict[str, Any]:
    spec = node(
        key,
        "ai",
        credential_id=credential_id,
        model=config.pop("model", DEFAULT_MODEL.get(provider, "model-x")),
        prompt=config.pop("prompt", "Greet {{ trigger.name }}"),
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


async def _api_text(client: AsyncClient, run_id: str) -> str:
    """Every text the API shows for the Run: the Run, its Steps, Attempts and events."""
    parts = [(await client.get(f"{RUNS}/{run_id}")).text]
    parts.append((await client.get(f"{RUNS}/{run_id}/steps")).text)
    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    for step in steps:
        parts.append((await client.get(f"{RUNS}/{run_id}/steps/{step['id']}/attempts")).text)
    parts.append((await client.get(f"{RUNS}/{run_id}/events", params={"limit": 100})).text)
    return "\n".join(parts)


def _json_reply(value: Any, status: int = 200, headers: dict[str, str] | None = None) -> Reply:
    return Reply(
        status=status,
        headers={"Content-Type": "application/json", **(headers or {})},
        body=json.dumps(value).encode(),
    )


def _body(raw: bytes) -> dict[str, Any]:
    value: dict[str, Any] = json.loads(raw)
    return value


ANTHROPIC_TEXT = {
    "content": [{"type": "text", "text": "Hello Ada"}],
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 12, "output_tokens": 4},
}
OPENAI_JSON = {
    "choices": [{"message": {"content": '{"name": "Ada"}'}, "finish_reason": "stop"}],
    "usage": {"prompt_tokens": 10, "completion_tokens": 5},
}
GEMINI_TEXT = {
    "candidates": [{"content": {"parts": [{"text": "Hello Ada"}]}, "finishReason": "STOP"}],
    "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 3},
}


# ---- one happy path per provider ---------------------------------------------------------------


async def test_anthropic_answers_with_text_and_sends_the_documented_request(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    credential = await _credential(owner, "anthropic", {"api_key": ANTHROPIC_KEY})
    scripted_http.script(ANTHROPIC_PATH, _json_reply(ANTHROPIC_TEXT))

    _run_id, steps = await _run(
        owner,
        engine_harness,
        [_ai(credential, "anthropic", model="claude-opus-5-5", system="Be brief", effort="low")],
    )

    assert steps["ask"]["status"] == "succeeded", steps
    assert steps["ask"]["output"] == {
        "provider": "anthropic",
        "model": "claude-opus-5-5",
        "text": "Hello Ada",
        "stop_reason": "end",
        "raw_stop_reason": "end_turn",
        "usage": {"input_tokens": 12, "output_tokens": 4},
    }
    [request] = scripted_http.requests(ANTHROPIC_PATH)
    assert request.headers["x-api-key"] == ANTHROPIC_KEY
    assert request.headers["anthropic-version"] == ai_providers.ANTHROPIC_VERSION
    assert _body(request.body) == {
        "model": "claude-opus-5-5",
        "max_tokens": 4096,
        "system": "Be brief",
        "messages": [{"role": "user", "content": "Greet Ada"}],
        "output_config": {"effort": "low"},
    }


async def test_openai_returns_parsed_json_for_a_schema(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    credential = await _credential(owner, "openai", {"api_key": OPENAI_KEY})
    scripted_http.script(OPENAI_PATH, _json_reply(OPENAI_JSON))
    schema = {"type": "object", "properties": {"name": {"type": "string"}}}

    _run_id, steps = await _run(
        owner,
        engine_harness,
        [_ai(credential, "openai", model="gpt-5", output_schema=schema, max_tokens=900)],
    )

    assert steps["ask"]["status"] == "succeeded", steps
    assert steps["ask"]["output"]["json"] == {"name": "Ada"}
    [request] = scripted_http.requests(OPENAI_PATH)
    assert request.headers["authorization"] == f"Bearer {OPENAI_KEY}"
    body = _body(request.body)
    assert body["max_completion_tokens"] == 900
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == schema


async def test_gemini_answers_with_text_under_the_key_header(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    credential = await _credential(owner, "gemini", {"api_key": GEMINI_KEY})
    scripted_http.script(GEMINI_PATH, _json_reply(GEMINI_TEXT))

    _run_id, steps = await _run(
        owner, engine_harness, [_ai(credential, "gemini", model="gemini-3-pro", effort="high")]
    )

    assert steps["ask"]["status"] == "succeeded", steps
    assert steps["ask"]["output"]["text"] == "Hello Ada"
    assert steps["ask"]["output"]["usage"] == {"input_tokens": 8, "output_tokens": 3}
    [request] = scripted_http.requests(GEMINI_PATH)
    assert request.headers["x-goog-api-key"] == GEMINI_KEY
    assert _body(request.body)["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "high"}


async def test_an_openai_compatible_server_is_reached_at_its_credential_base_url(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    # Loopback is the one address the test policy reaches; the path proves the base URL is used.
    base = f"http://127.0.0.1:{scripted_http.port}/compat/v1/"
    credential = await _credential(
        owner, "openai_compatible", {"base_url": base, "api_key": COMPAT_KEY}
    )
    scripted_http.script(COMPAT_PATH, _json_reply(OPENAI_JSON))

    _run_id, steps = await _run(
        owner, engine_harness, [_ai(credential, "openai_compatible", model="llama3")]
    )

    assert steps["ask"]["status"] == "succeeded", steps
    assert steps["ask"]["output"]["text"] == '{"name": "Ada"}'
    [request] = scripted_http.requests(COMPAT_PATH)
    assert request.headers["authorization"] == f"Bearer {COMPAT_KEY}"
    assert _body(request.body)["max_tokens"] == 4096


async def test_a_local_compatible_server_needs_no_key_and_sends_no_authorization(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    base = f"http://127.0.0.1:{scripted_http.port}/compat/v1"
    credential = await _credential(owner, "openai_compatible", {"base_url": base})
    scripted_http.script(COMPAT_PATH, _json_reply(OPENAI_JSON))

    _run_id, steps = await _run(
        owner, engine_harness, [_ai(credential, "openai_compatible", model="llama3")]
    )

    assert steps["ask"]["status"] == "succeeded", steps
    [request] = scripted_http.requests(COMPAT_PATH)
    assert "authorization" not in request.headers


# ---- credentials ------------------------------------------------------------------------------


async def test_a_credential_of_a_non_ai_kind_is_refused_before_any_request(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    bearer = await _credential(owner, "bearer", {"token": "tok-abcdef"})

    _run_id, steps = await _run(owner, engine_harness, [_ai(bearer, "anthropic")])

    assert steps["ask"]["status"] == "failed"
    assert steps["ask"]["error"]["error_class"] == "credential_kind_mismatch"
    assert steps["ask"]["attempt"] == 1
    assert scripted_http.requests(ANTHROPIC_PATH) == []


@pytest.mark.parametrize(
    ("kind", "secret"),
    [
        ("openai_compatible", {"base_url": "https://example.test/v1?key=1"}),
        ("openai_compatible", {"base_url": "ftp://example.test/v1"}),
        ("openai_compatible", {"base_url": "https://user:pw@example.test/v1"}),
        ("anthropic", {"api_key": ""}),
    ],
)
async def test_an_invalid_provider_secret_is_refused_when_stored(
    owner: AsyncClient, kind: str, secret: dict[str, str]
) -> None:
    response = await owner.post(
        CREDENTIALS, json={"name": f"bad-{uuid.uuid4().hex[:6]}", "kind": kind, "secret": secret}
    )

    assert response.status_code == 422, response.text


# ---- provider failures ------------------------------------------------------------------------


async def test_a_rate_limit_is_retried_after_its_retry_after_then_succeeds(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    credential = await _credential(owner, "anthropic", {"api_key": ANTHROPIC_KEY})
    scripted_http.script(
        ANTHROPIC_PATH,
        _json_reply(
            {"type": "error", "error": {"type": "rate_limit_error", "message": "slow down"}},
            429,
            {"retry-after": "120"},
        ),
        _json_reply(ANTHROPIC_TEXT),
    )
    spec = _ai(credential, "anthropic")
    spec["retry"] = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 300}

    run_id, steps = await _run(owner, engine_harness, [spec])
    assert steps["ask"]["status"] == "queued", steps

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()
    assert (await _steps(owner, run_id))["ask"]["status"] == "queued"
    assert len(scripted_http.requests(ANTHROPIC_PATH)) == 1

    db.advance_time(timedelta(seconds=120))
    await engine_harness.run_until_idle()
    final = (await _steps(owner, run_id))["ask"]
    assert final["status"] == "succeeded", final
    assert final["output"]["text"] == "Hello Ada"
    assert len(scripted_http.requests(ANTHROPIC_PATH)) == 2


async def test_an_openai_quota_error_is_fatal_and_not_retried(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    credential = await _credential(owner, "openai", {"api_key": OPENAI_KEY})
    scripted_http.script(
        OPENAI_PATH,
        _json_reply(
            {"error": {"message": "You exceeded your quota.", "code": "insufficient_quota"}},
            429,
        ),
    )
    spec = _ai(credential, "openai")
    spec["retry"] = {"max_attempts": 4, "base_delay_s": 1, "max_delay_s": 1}

    _run_id, steps = await _run(owner, engine_harness, [spec])

    assert steps["ask"]["error"]["error_class"] == "ai_quota_exhausted"
    assert steps["ask"]["attempt"] == 1
    assert len(scripted_http.requests(OPENAI_PATH)) == 1


@pytest.mark.parametrize(
    ("reply", "error_class"),
    [
        (
            _json_reply(
                {"type": "error", "error": {"type": "invalid_request_error", "message": "bad"}}, 400
            ),
            "ai_bad_request",
        ),
        (
            _json_reply(
                {"type": "error", "error": {"type": "not_found_error", "message": "no model"}}, 404
            ),
            "ai_model_not_found",
        ),
    ],
)
async def test_a_client_error_from_the_provider_is_fatal_with_its_message(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    reply: Reply,
    error_class: str,
) -> None:
    credential = await _credential(owner, "anthropic", {"api_key": ANTHROPIC_KEY})
    scripted_http.script(ANTHROPIC_PATH, reply)

    _run_id, steps = await _run(owner, engine_harness, [_ai(credential, "anthropic")])

    assert steps["ask"]["error"]["error_class"] == error_class
    assert steps["ask"]["attempt"] == 1
    assert len(scripted_http.requests(ANTHROPIC_PATH)) == 1


# ---- refusal, truncation and schema answers ---------------------------------------------------


async def test_a_refusal_fails_the_step_fatal_with_the_category(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    credential = await _credential(owner, "anthropic", {"api_key": ANTHROPIC_KEY})
    scripted_http.script(
        ANTHROPIC_PATH,
        _json_reply(
            {"content": [], "stop_reason": "refusal", "stop_details": {"category": "cyber"}}
        ),
    )

    _run_id, steps = await _run(owner, engine_harness, [_ai(credential, "anthropic")])

    assert steps["ask"]["error"]["error_class"] == "ai_refused"
    assert "cyber" in steps["ask"]["error"]["message"]
    assert steps["ask"]["attempt"] == 1


async def test_a_truncated_answer_fails_the_step_fatal(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    credential = await _credential(owner, "openai", {"api_key": OPENAI_KEY})
    scripted_http.script(
        OPENAI_PATH,
        _json_reply({"choices": [{"message": {"content": "Hel"}, "finish_reason": "length"}]}),
    )

    _run_id, steps = await _run(owner, engine_harness, [_ai(credential, "openai")])

    assert steps["ask"]["error"]["error_class"] == "ai_truncated"
    assert steps["ask"]["attempt"] == 1


async def test_a_schema_answer_that_is_not_json_fails_the_step_fatal(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    credential = await _credential(owner, "gemini", {"api_key": GEMINI_KEY})
    scripted_http.script(
        GEMINI_PATH,
        _json_reply(
            {
                "candidates": [
                    {"content": {"parts": [{"text": "Ada, probably"}]}, "finishReason": "STOP"}
                ]
            }
        ),
    )
    schema = {"type": "object"}

    _run_id, steps = await _run(
        owner, engine_harness, [_ai(credential, "gemini", output_schema=schema)]
    )

    assert steps["ask"]["error"]["error_class"] == "ai_invalid_json"


async def test_a_schema_answer_that_is_json_but_not_an_object_fails_the_step(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    credential = await _credential(owner, "openai", {"api_key": OPENAI_KEY})
    scripted_http.script(
        OPENAI_PATH,
        _json_reply({"choices": [{"message": {"content": "[1, 2]"}, "finish_reason": "stop"}]}),
    )

    _run_id, steps = await _run(
        owner, engine_harness, [_ai(credential, "openai", output_schema={"type": "object"})]
    )

    assert steps["ask"]["error"]["error_class"] == "ai_invalid_json"


# ---- side effects: a Replay returns the recorded answer ---------------------------------------


async def test_a_replay_returns_the_recorded_answer_and_asks_the_provider_nothing(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    credential = await _credential(owner, "anthropic", {"api_key": ANTHROPIC_KEY})
    scripted_http.script(ANTHROPIC_PATH, _json_reply(ANTHROPIC_TEXT))
    scripted_http.script("/flaky", Reply.text("down", status=500), _json_reply({"ok": 1}))
    flaky = node("after", "http", method="GET", url=scripted_http.url("/flaky"))
    flaky["retry"] = dict(ONE_ATTEMPT)
    workflow_id = await publish_workflow(
        owner,
        graph([_ai(credential, "anthropic"), flaky], [edge("e_af", "ask", "after")]),
    )
    started = await owner.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {"name": "Ada"}})
    run_id = started.json()["id"]
    await engine_harness.run_until_idle()
    assert (await owner.get(f"{RUNS}/{run_id}")).json()["status"] == "failed"
    assert len(scripted_http.requests(ANTHROPIC_PATH)) == 1

    replay = await owner.post(f"{RUNS}/{run_id}/replay", json={"from_node_key": "ask"})
    assert replay.status_code == 201, replay.text
    await engine_harness.run_until_idle()

    steps = await _steps(owner, replay.json()["id"])
    assert steps["ask"]["status"] == "succeeded"
    assert steps["ask"]["output"]["text"] == "Hello Ada"
    assert steps["after"]["status"] == "succeeded"
    assert len(scripted_http.requests(ANTHROPIC_PATH)) == 1


# ---- pacing -----------------------------------------------------------------------------------


async def test_requests_are_paced_per_credential_at_fifty_a_minute(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    credential = await _credential(owner, "anthropic", {"api_key": ANTHROPIC_KEY})
    scripted_http.script(ANTHROPIC_PATH, _json_reply(ANTHROPIC_TEXT))
    keys = [f"a{i:02d}" for i in range(51)]
    workflow_id = await publish_workflow(
        owner, graph([_ai(credential, "anthropic", key=key) for key in keys])
    )
    started = await owner.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {"name": "Ada"}})
    run_id = started.json()["id"]

    await engine_harness.run_until_idle()

    steps = await _steps(owner, run_id)
    assert [steps[key]["status"] for key in keys].count("succeeded") == 50
    assert len(scripted_http.requests(ANTHROPIC_PATH)) == 50

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()

    steps = await _steps(owner, run_id)
    assert all(steps[key]["status"] == "succeeded" for key in keys)
    assert len(scripted_http.requests(ANTHROPIC_PATH)) == 51


# ---- redaction: no key appears in anything the API shows ---------------------------------------


@pytest.mark.parametrize(
    ("kind", "secret", "key", "provider", "path", "reply"),
    [
        (
            "anthropic",
            {"api_key": ANTHROPIC_KEY},
            ANTHROPIC_KEY,
            "anthropic",
            ANTHROPIC_PATH,
            _json_reply(ANTHROPIC_TEXT),
        ),
        (
            "openai",
            {"api_key": OPENAI_KEY},
            OPENAI_KEY,
            "openai",
            OPENAI_PATH,
            _json_reply(OPENAI_JSON),
        ),
        (
            "gemini",
            {"api_key": GEMINI_KEY},
            GEMINI_KEY,
            "gemini",
            GEMINI_PATH,
            _json_reply(GEMINI_TEXT),
        ),
    ],
)
async def test_a_key_never_appears_in_the_run_on_success(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    kind: str,
    secret: dict[str, str],
    key: str,
    provider: str,
    path: str,
    reply: Reply,
) -> None:
    credential = await _credential(owner, kind, secret)
    scripted_http.script(path, reply)

    run_id, steps = await _run(owner, engine_harness, [_ai(credential, provider)])

    assert steps["ask"]["status"] == "succeeded", steps
    assert key not in await _api_text(owner, run_id)


async def test_a_provider_error_that_echoes_the_gemini_key_does_not_show_it(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    credential = await _credential(owner, "gemini", {"api_key": GEMINI_KEY})
    scripted_http.script(
        GEMINI_PATH,
        _json_reply({"error": {"code": 400, "message": f"API key {GEMINI_KEY} is not valid"}}, 400),
    )

    run_id, steps = await _run(owner, engine_harness, [_ai(credential, "gemini")])

    assert steps["ask"]["status"] == "failed"
    assert GEMINI_KEY not in await _api_text(owner, run_id)


async def test_an_openai_compatible_key_and_base_url_never_appear(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    base = f"http://127.0.0.1:{scripted_http.port}/compat/v1"
    credential = await _credential(
        owner, "openai_compatible", {"base_url": base, "api_key": COMPAT_KEY}
    )
    scripted_http.script(
        COMPAT_PATH,
        _json_reply({"error": {"message": f"bad key {COMPAT_KEY}"}}, 401),
    )

    run_id, steps = await _run(owner, engine_harness, [_ai(credential, "openai_compatible")])

    assert steps["ask"]["error"]["error_class"] == "ai_unauthorized"
    text = await _api_text(owner, run_id)
    assert COMPAT_KEY not in text
    assert base not in text


# ---- the catalog ------------------------------------------------------------------------------


async def test_the_ai_node_is_in_the_node_catalog_with_its_fields(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    client = await as_workspace(ws.id, "editor")

    response = await client.get(NODE_TYPES)

    assert response.status_code == 200, response.text
    items = {(item["type"], item["type_version"]): item for item in response.json()}
    ai_item = items[("ai", 1)]
    assert ai_item["ports"] == ["main"]
    schema = ai_item["config_schema"]
    assert {"credential_id", "model", "prompt", "max_tokens", "output_schema"} <= set(
        schema["properties"]
    )
    assert "provider" not in schema["properties"]
    assert {"credential_id", "model", "prompt"} <= set(schema["required"])
    assert "description" in schema["properties"]["model"]
