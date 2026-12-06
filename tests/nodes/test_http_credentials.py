"""The HTTP Node bound to credentials (spec "Secrets"), and redaction end to end.

Each test creates credentials through the API, publishes a Workflow whose HTTP Node names one,
runs it on the engine harness against the scripted server, and reads the results back through
the API. The redaction tests then search every API-visible text of the Run for the secret.
"""

import base64
import json
import uuid
from typing import Any
from urllib.parse import parse_qs, quote, quote_plus, urlsplit

import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import Reply, ScriptedHttpServer
from tests.harness.workflows import graph, node, publish_workflow

CREDENTIALS = "/api/v1/credentials"
WORKFLOWS = "/api/v1/workflows"
# Chosen so that each encoding differs: "/", "+" and "=" change in base64 and in URL encoding.
SECRET = "Sup3r/Secret+Val=ue"


@pytest_asyncio.fixture(loop_scope="function")
async def owner_ws(workspace_factory: WorkspaceFactory) -> uuid.UUID:
    ws = await workspace_factory.create()
    return ws.id


@pytest_asyncio.fixture(loop_scope="function")
async def owner(owner_ws: uuid.UUID, as_workspace: AsWorkspace) -> AsyncClient:
    return await as_workspace(owner_ws, "owner")


async def _credential(client: AsyncClient, kind: str, secret: dict[str, str]) -> str:
    response = await client.post(
        CREDENTIALS, json={"name": f"{kind}-{uuid.uuid4().hex[:6]}", "kind": kind, "secret": secret}
    )
    assert response.status_code == 201, response.text
    credential_id: str = response.json()["id"]
    return credential_id


async def _run_http(
    client: AsyncClient, engine_harness: EngineHarness, **config: Any
) -> tuple[str, dict[str, Any]]:
    """Publish a one-node HTTP Workflow, run it, and return (run_id, its Step). The Node makes
    one Attempt, so a failure is final (retries: see tests/nodes/test_http_classification.py)."""
    fetch = node("fetch", "http", **config)
    fetch["retry"] = {"max_attempts": 1, "base_delay_s": 2, "max_delay_s": 300}
    workflow_id = await publish_workflow(client, graph([fetch]))
    started = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
    assert started.status_code == 201, started.text
    run_id: str = started.json()["id"]
    await engine_harness.run_until_idle()
    steps = (await client.get(f"/api/v1/runs/{run_id}/steps")).json()["items"]
    return run_id, steps[0]


def _echo(scripted_http: ScriptedHttpServer, path: str) -> None:
    scripted_http.echo(path)


# ---- binding: each kind arrives as the spec says ------------------------------------------


async def test_a_bearer_credential_sends_the_authorization_header(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    _echo(scripted_http, "/echo")
    credential_id = await _credential(owner, "bearer", {"token": SECRET})

    _run, step = await _run_http(
        owner, engine_harness, url=scripted_http.url("/echo"), credential_id=credential_id
    )

    assert step["status"] == "succeeded"
    [request] = scripted_http.requests("/echo")
    assert request.headers["authorization"] == f"Bearer {SECRET}"


async def test_a_header_credential_sends_the_named_header(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    _echo(scripted_http, "/echo")
    credential_id = await _credential(
        owner, "header", {"header_name": "X-Api-Key", "value": SECRET}
    )

    await _run_http(
        owner, engine_harness, url=scripted_http.url("/echo"), credential_id=credential_id
    )

    [request] = scripted_http.requests("/echo")
    assert request.headers["x-api-key"] == SECRET


async def test_a_basic_credential_sends_base64_of_username_and_password(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    _echo(scripted_http, "/echo")
    credential_id = await _credential(owner, "basic", {"username": "alice", "password": SECRET})

    await _run_http(
        owner, engine_harness, url=scripted_http.url("/echo"), credential_id=credential_id
    )

    [request] = scripted_http.requests("/echo")
    expected = base64.b64encode(f"alice:{SECRET}".encode()).decode()
    assert request.headers["authorization"] == f"Basic {expected}"


async def test_a_query_credential_appends_its_encoded_parameter(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    _echo(scripted_http, "/echo")
    credential_id = await _credential(owner, "query", {"param": "api_key", "value": SECRET})

    await _run_http(
        owner,
        engine_harness,
        url=scripted_http.url("/echo?page=2"),
        credential_id=credential_id,
    )

    [request] = scripted_http.requests("/echo")
    query = parse_qs(urlsplit(request.target).query)
    assert query == {"page": ["2"], "api_key": [SECRET]}


async def test_the_credential_replaces_a_configured_authorization_header(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    _echo(scripted_http, "/echo")
    credential_id = await _credential(owner, "bearer", {"token": SECRET})

    await _run_http(
        owner,
        engine_harness,
        url=scripted_http.url("/echo"),
        headers={"authorization": "Basic Zm9vOmJhcg=="},
        credential_id=credential_id,
    )

    [request] = scripted_http.requests("/echo")
    assert request.headers["authorization"] == f"Bearer {SECRET}"


# ---- the Step fails fatally when the credential cannot be used -----------------------------


async def _assert_fatal(
    step: dict[str, Any], error_class: str, scripted_http: ScriptedHttpServer
) -> None:
    assert step["status"] == "failed"
    assert step["error"]["error_class"] == error_class
    assert step["attempt"] == 1
    assert scripted_http.requests("/echo") == []


async def test_a_missing_credential_fails_the_step_fatally_with_one_attempt(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    _echo(scripted_http, "/echo")

    _run, step = await _run_http(
        owner, engine_harness, url=scripted_http.url("/echo"), credential_id=str(uuid.uuid4())
    )

    await _assert_fatal(step, "missing_credential", scripted_http)


async def test_another_workspaces_credential_is_missing_here(
    owner: AsyncClient,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    _echo(scripted_http, "/echo")
    other = await workspace_factory.create()
    foreign = await _credential(await as_workspace(other.id, "owner"), "bearer", {"token": SECRET})

    _run, step = await _run_http(
        owner, engine_harness, url=scripted_http.url("/echo"), credential_id=foreign
    )

    await _assert_fatal(step, "missing_credential", scripted_http)


async def test_a_discord_credential_cannot_be_used_by_an_http_request(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    _echo(scripted_http, "/echo")
    hook = await _credential(
        owner,
        "discord_webhook",
        {"url": "https://discord.com/api/webhooks/123456/abcdefgh"},
    )

    _run, step = await _run_http(
        owner, engine_harness, url=scripted_http.url("/echo"), credential_id=hook
    )

    await _assert_fatal(step, "credential_kind_mismatch", scripted_http)


async def test_a_secret_that_no_longer_decrypts_fails_as_unreadable(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    _echo(scripted_http, "/echo")
    credential_id = await _credential(owner, "bearer", {"token": SECRET})
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE credentials SET ciphertext = set_byte(ciphertext, 0, "
                "get_byte(ciphertext, 0) # 1) WHERE id = :id"
            ),
            {"id": uuid.UUID(credential_id)},
        )

    _run, step = await _run_http(
        owner, engine_harness, url=scripted_http.url("/echo"), credential_id=credential_id
    )

    await _assert_fatal(step, "credential_unreadable", scripted_http)


async def test_a_template_cannot_reach_a_credential(
    owner: AsyncClient,
    scripted_http: ScriptedHttpServer,
) -> None:
    """Templates have no `credentials` root (rule 7 rejects it), and a credential id is a literal
    field, so a `{{ }}` there is never resolved into a credential. Both are refused at save."""
    _echo(scripted_http, "/echo")
    via_root = await owner.post(
        WORKFLOWS,
        json={
            "name": "template root",
            "draft": graph(
                [
                    node(
                        "fetch",
                        "http",
                        url=scripted_http.url("/echo"),
                        headers={"Authorization": "{{ credentials.token }}"},
                    )
                ]
            ),
        },
    )
    # Saved with the issue, so the author can fix it; publishing refuses it.
    assert via_root.status_code == 201, via_root.text
    assert [i["code"] for i in via_root.json()["draft_issues"]] == ["template_unknown_root"]

    via_id = await owner.post(
        WORKFLOWS,
        json={
            "name": "template id",
            "draft": graph(
                [
                    node(
                        "fetch",
                        "http",
                        url=scripted_http.url("/echo"),
                        credential_id="{{ trigger.id }}",
                    )
                ]
            ),
        },
    )
    assert via_id.status_code == 201, via_id.text
    assert via_id.json()["draft_issues"], via_id.text


# ---- redaction, end to end -----------------------------------------------------------------


def _forms(secret: str) -> set[str]:
    raw = secret.encode()
    forms = {
        secret,
        base64.b64encode(raw).decode(),
        base64.b64encode(raw).decode().rstrip("="),
        base64.urlsafe_b64encode(raw).decode(),
        base64.urlsafe_b64encode(raw).decode().rstrip("="),
        quote(secret, safe=""),
        quote(secret),
        quote_plus(secret, safe=""),
        quote_plus(secret),
    }
    return forms


async def _assert_no_secret_in_api(
    client: AsyncClient, run_id: str, secret: str, *, expect_redacted: bool = True
) -> None:
    """Every API-visible text of the Run, searched for the raw and every encoded secret form."""
    texts = [
        (await client.get(f"/api/v1/runs/{run_id}")).text,
        (await client.get(f"/api/v1/runs/{run_id}/steps")).text,
        (await client.get(f"/api/v1/runs/{run_id}/events", params={"limit": "500"})).text,
    ]
    for body in texts:
        for form in _forms(secret):
            assert form not in body, f"a secret form leaked: {form!r}"
    if expect_redacted:
        assert "[REDACTED]" in texts[1] + texts[2]


async def test_an_echoed_authorization_header_is_scrubbed_everywhere(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    _echo(scripted_http, "/echo")
    credential_id = await _credential(owner, "bearer", {"token": SECRET})

    run_id, step = await _run_http(
        owner, engine_harness, url=scripted_http.url("/echo?x=1"), credential_id=credential_id
    )

    assert step["status"] == "succeeded"
    assert step["output"]["body"]["headers"]["authorization"] == "Bearer [REDACTED]"
    await _assert_no_secret_in_api(owner, run_id, SECRET)


async def test_an_echoed_query_parameter_is_scrubbed_in_its_encoded_form(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    _echo(scripted_http, "/echo")
    credential_id = await _credential(owner, "query", {"param": "api_key", "value": SECRET})

    run_id, step = await _run_http(
        owner, engine_harness, url=scripted_http.url("/echo"), credential_id=credential_id
    )

    assert step["status"] == "succeeded"
    assert "api_key=" in step["output"]["body"]["target"]
    await _assert_no_secret_in_api(owner, run_id, SECRET)


async def test_a_response_carrying_the_secret_in_other_encodings_is_scrubbed(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    raw = SECRET.encode()
    scripted_http.script(
        "/forms",
        Reply.json(
            {
                "plain": SECRET,
                "b64": base64.b64encode(raw).decode(),
                "b64_nopad": base64.b64encode(raw).decode().rstrip("="),
                "urlsafe": base64.urlsafe_b64encode(raw).decode(),
                "quoted": quote(SECRET, safe=""),
                "plus": quote_plus(SECRET),
                "nested": {SECRET: [quote(SECRET)]},
            }
        ),
    )
    credential_id = await _credential(owner, "bearer", {"token": SECRET})

    run_id, step = await _run_http(
        owner, engine_harness, url=scripted_http.url("/forms"), credential_id=credential_id
    )

    assert step["status"] == "succeeded"
    assert SECRET not in json.dumps(step["output"])
    await _assert_no_secret_in_api(owner, run_id, SECRET)


async def test_a_failing_request_message_carrying_the_query_secret_is_scrubbed(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    scripted_http.script("/drop", Reply.drop())
    credential_id = await _credential(owner, "query", {"param": "api_key", "value": SECRET})

    run_id, step = await _run_http(
        owner, engine_harness, url=scripted_http.url("/drop"), credential_id=credential_id
    )

    assert step["status"] == "failed"
    await _assert_no_secret_in_api(owner, run_id, SECRET, expect_redacted=False)


async def test_a_secret_typed_into_the_config_is_scrubbed_from_the_stored_input(
    owner: AsyncClient, engine_harness: EngineHarness, scripted_http: ScriptedHttpServer
) -> None:
    """The author pasted the value into the URL. The input is stored before the credential is
    fetched, and it is rewritten after the fetch, so the stored input holds no secret either."""
    _echo(scripted_http, "/echo")
    credential_id = await _credential(owner, "bearer", {"token": SECRET})

    run_id, step = await _run_http(
        owner,
        engine_harness,
        url=scripted_http.url(f"/echo?pasted={quote(SECRET)}"),
        credential_id=credential_id,
    )

    assert step["status"] == "succeeded"
    assert "pasted=" in json.dumps(step["input"])
    await _assert_no_secret_in_api(owner, run_id, SECRET)
