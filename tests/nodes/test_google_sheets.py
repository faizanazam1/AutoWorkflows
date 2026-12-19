"""The Google Sheets Node and the google_service_account Credential (ticket 07, spec "Secrets" and
"Outbound integrations").

Each test stores a service account key through the API, publishes a Workflow whose Google Sheets
Node names it, runs it on the engine harness and reads the results back through the API. The
scripted server stands in for both the token endpoint and the Sheets API: the key's token_uri and
the Node's base URL point at it, so the tests see every request the engine sends. The RSA key pair
is generated per module, never committed.
"""

import base64
import json
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs

import pytest
import pytest_asyncio
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from httpx import AsyncClient

import autoworkflows.domain.credentials as credential_rules
import autoworkflows.nodes.google_sheets as sheets_node
from tests.harness.auth import AsWorkspace, CreatedWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import Reply, ScriptedHttpServer
from tests.harness.workflows import edge, graph, node, publish_workflow

CREDENTIALS = "/api/v1/credentials"
WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
TOKEN_PATH = "/token"
SHEETS_ROOT = "/v4/spreadsheets"
SHEET = "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgvE2upms"
READ_PATH = f"{SHEETS_ROOT}/{SHEET}/values/Sheet1%21A%3AD"
APPEND_PATH = f"{READ_PATH}:append"
ACCESS_TOKEN = "ya29.redaction-token-value"
CLIENT_EMAIL = "sheets-bot@demo-project.iam.gserviceaccount.com"
RETRY = {"max_attempts": 3, "base_delay_s": 1, "max_delay_s": 1}


@pytest.fixture(scope="module")
def service_key() -> Iterator[tuple[str, rsa.RSAPublicKey]]:
    """A PKCS#8 PEM private key (what Google issues) and its public half, for this module."""
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    yield pem, private.public_key()


@pytest.fixture(autouse=True)
def scripted_google(monkeypatch: pytest.MonkeyPatch, scripted_http: ScriptedHttpServer) -> None:
    """The scripted server is the token endpoint and the Sheets API. Its token endpoint is the one
    accepted token_uri (domain/credentials.py), and the Node's base URL is pointed at it."""
    monkeypatch.setattr(
        credential_rules,
        "GOOGLE_TOKEN_URIS",
        (*credential_rules.GOOGLE_TOKEN_URIS, scripted_http.url(TOKEN_PATH)),
    )
    monkeypatch.setattr(sheets_node, "SHEETS_API_BASE", scripted_http.url(SHEETS_ROOT))


@pytest_asyncio.fixture(loop_scope="function")
async def owner(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws: CreatedWorkspace = await workspace_factory.create()
    return await as_workspace(ws.id, "owner")


def _key_json(pem: str, token_uri: str, **overrides: Any) -> str:
    """The downloaded key file. Indented, as Google writes it, so it has line breaks."""
    key: dict[str, Any] = {
        "type": "service_account",
        "project_id": "demo-project",
        "private_key_id": "key-1",
        "private_key": pem,
        "client_email": CLIENT_EMAIL,
        "client_id": "104",
        "token_uri": token_uri,
    }
    key.update(overrides)
    return json.dumps(key, indent=2)


async def _service_credential(
    client: AsyncClient, scripted_http: ScriptedHttpServer, pem: str, scopes: str | None = None
) -> str:
    secret: dict[str, str] = {"key_json": _key_json(pem, scripted_http.url(TOKEN_PATH))}
    if scopes is not None:
        secret["scopes"] = scopes
    response = await client.post(
        CREDENTIALS,
        json={
            "name": f"sheets-{uuid.uuid4().hex[:6]}",
            "kind": "google_service_account",
            "secret": secret,
        },
    )
    assert response.status_code == 201, response.text
    credential_id: str = response.json()["id"]
    return credential_id


def _token_reply() -> Reply:
    return Reply.json({"access_token": ACCESS_TOKEN, "expires_in": 3600, "token_type": "Bearer"})


def _sheets(
    credential_id: str,
    key: str = "sheets",
    operation: str = "read_range",
    **config: Any,
) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "operation": operation,
        "credential_id": credential_id,
        "spreadsheet_id": SHEET,
        "range": "Sheet1!A:D",
    }
    fields.update(config)
    spec = node(key, "google_sheets", **fields)
    spec["retry"] = dict(RETRY)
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
    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    parts.append(json.dumps(steps))
    for step in steps:
        parts.append((await client.get(f"{RUNS}/{run_id}/steps/{step['id']}/attempts")).text)
    parts.append((await client.get(f"{RUNS}/{run_id}/events", params={"limit": 100})).text)
    return "\n".join(parts)


def _token_requests(scripted_http: ScriptedHttpServer) -> list[Any]:
    return scripted_http.requests(TOKEN_PATH)


def _values(*rows: list[str]) -> Reply:
    return Reply.json({"range": "Sheet1!A1:D3", "majorDimension": "ROWS", "values": list(rows)})


# ---- the token exchange ----------------------------------------------------------------------


async def test_the_assertion_is_a_signed_jwt_and_the_token_is_used_as_a_bearer(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    pem, public = service_key
    credential = await _service_credential(owner, scripted_http, pem)
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(READ_PATH, _values(["name", "email"]))

    _run_id, steps = await _run(owner, engine_harness, [_sheets(credential)])

    assert steps["sheets"]["status"] == "succeeded", steps
    token_request = _token_requests(scripted_http)[0]
    form = parse_qs(token_request.body.decode("ascii"))
    assert form["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"]
    signing_input, _, signature = form["assertion"][0].rpartition(".")
    public.verify(
        _b64_decode(signature), signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
    )
    header, claims = (json.loads(_b64_decode(part)) for part in signing_input.split("."))
    assert header == {"alg": "RS256", "typ": "JWT"}
    assert claims["iss"] == CLIENT_EMAIL
    assert claims["aud"] == scripted_http.url(TOKEN_PATH)
    assert claims["scope"] == "https://www.googleapis.com/auth/spreadsheets"
    assert claims["exp"] - claims["iat"] == 3600
    read = scripted_http.requests(READ_PATH)[0]
    assert read.headers["authorization"] == f"Bearer {ACCESS_TOKEN}"


async def test_two_steps_in_one_run_make_one_token_exchange(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(READ_PATH, _values(["a"]))
    spec_list = [_sheets(credential, "first"), _sheets(credential, "second")]

    _run_id, steps = await _run(owner, engine_harness, spec_list, [edge("e1", "first", "second")])

    assert steps["first"]["status"] == "succeeded", steps
    assert steps["second"]["status"] == "succeeded", steps
    assert len(_token_requests(scripted_http)) == 1


async def test_an_edited_credential_is_exchanged_again(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    pem = service_key[0]
    credential = await _service_credential(owner, scripted_http, pem)
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(READ_PATH, _values(["a"]))
    await _run(owner, engine_harness, [_sheets(credential)])
    assert len(_token_requests(scripted_http)) == 1

    # The cache is keyed by the Credential's updated_at, which is the database clock. The test
    # clock is fixed, so it moves on before the edit for the edit to be a new version.
    db.advance_time(timedelta(seconds=1))
    edited = await owner.put(
        f"{CREDENTIALS}/{credential}",
        json={
            "name": "sheets-edited",
            "secret": {
                "key_json": _key_json(pem, scripted_http.url(TOKEN_PATH)),
                "scopes": "https://www.googleapis.com/auth/spreadsheets.readonly",
            },
        },
    )
    assert edited.status_code == 200, edited.text
    await _run(owner, engine_harness, [_sheets(credential)])

    assert len(_token_requests(scripted_http)) == 2


async def test_a_cached_token_is_reused_until_five_minutes_before_it_expires(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(READ_PATH, _values(["a"]))
    await _run(owner, engine_harness, [_sheets(credential)])
    # Google's token lasts an hour; the engine refreshes five minutes before that.
    db.advance_time(timedelta(minutes=10))
    await _run(owner, engine_harness, [_sheets(credential)])
    assert len(_token_requests(scripted_http)) == 1

    db.advance_time(timedelta(minutes=50))
    await _run(owner, engine_harness, [_sheets(credential)])
    assert len(_token_requests(scripted_http)) == 2


async def test_an_invalid_grant_is_fatal_and_shows_googles_description(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(
        TOKEN_PATH,
        Reply.json(
            {"error": "invalid_grant", "error_description": "Invalid JWT Signature."}, status=400
        ),
    )

    _run_id, steps = await _run(owner, engine_harness, [_sheets(credential)])

    assert steps["sheets"]["status"] == "failed"
    assert steps["sheets"]["error"]["error_class"] == "google_auth_failed"
    assert "Invalid JWT Signature." in steps["sheets"]["error"]["message"]
    assert steps["sheets"]["attempt"] == 1
    assert scripted_http.requests(READ_PATH) == []


async def test_a_token_endpoint_outage_is_retried(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, Reply.text("unavailable", status=503), _token_reply())
    scripted_http.script(READ_PATH, _values(["a"]))

    run_id, _ = await _run(owner, engine_harness, [_sheets(credential)])
    db.advance_time(timedelta(minutes=1))
    await engine_harness.run_until_idle()

    step = (await _steps(owner, run_id))["sheets"]
    assert step["status"] == "succeeded"
    assert step["attempt"] == 2


# ---- the Sheets calls ------------------------------------------------------------------------


async def test_append_rows_posts_the_rows_and_outputs_what_sheets_wrote(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(
        APPEND_PATH,
        Reply.json(
            {
                "spreadsheetId": SHEET,
                "updates": {
                    "updatedRange": "Sheet1!A4:B4",
                    "updatedRows": 1,
                    "updatedColumns": 2,
                    "updatedCells": 2,
                },
            }
        ),
    )
    spec = _sheets(
        credential,
        operation="append_rows",
        values=[["Ada", "ada@example.com"]],
        value_input_option="RAW",
    )

    _run_id, steps = await _run(owner, engine_harness, [spec])

    assert steps["sheets"]["status"] == "succeeded", steps
    assert steps["sheets"]["output"] == {"updated_range": "Sheet1!A4:B4", "updated_rows": 1}
    post = scripted_http.requests(APPEND_PATH)[0]
    assert post.method == "POST"
    assert json.loads(post.body) == {"values": [["Ada", "ada@example.com"]]}
    assert "valueInputOption=RAW" in post.target


async def test_values_can_come_from_a_template_that_evaluates_to_rows(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(
        APPEND_PATH, Reply.json({"updates": {"updatedRange": "Sheet1!A2:A3", "updatedRows": 2}})
    )
    spec = _sheets(credential, operation="append_rows", values="{{ trigger.rows }}")
    workflow_id = await publish_workflow(owner, graph([spec]))
    started = await owner.post(
        f"{WORKFLOWS}/{workflow_id}/runs",
        json={"payload": {"rows": [["x"], ["y"]]}},
    )
    assert started.status_code == 201, started.text
    await engine_harness.run_until_idle()

    post = scripted_http.requests(APPEND_PATH)[0]
    assert json.loads(post.body) == {"values": [["x"], ["y"]]}


async def test_read_range_with_a_header_row_returns_objects_keyed_by_the_first_row(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(
        READ_PATH,
        _values(["name", "email"], ["Ada", "ada@example.com"], ["Grace"]),
    )

    _run_id, steps = await _run(owner, engine_harness, [_sheets(credential, header_row=True)])

    assert steps["sheets"]["status"] == "succeeded", steps
    assert steps["sheets"]["output"] == {
        "range": "Sheet1!A1:D3",
        "rows": [
            {"name": "Ada", "email": "ada@example.com"},
            {"name": "Grace", "email": ""},
        ],
    }


async def test_read_range_without_a_header_row_returns_the_grid(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(READ_PATH, _values(["a", "b"]))

    _run_id, steps = await _run(owner, engine_harness, [_sheets(credential)])

    assert steps["sheets"]["output"]["rows"] == [["a", "b"]]


async def test_a_sheet_not_shared_with_the_service_account_is_fatal_and_names_it(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(
        READ_PATH,
        Reply.json({"error": {"code": 403, "message": "The caller does not have access"}}, 403),
    )

    _run_id, steps = await _run(owner, engine_harness, [_sheets(credential)])

    error = steps["sheets"]["error"]
    assert steps["sheets"]["status"] == "failed"
    assert error["error_class"] == "google_sheet_forbidden"
    assert error["message"] == f"Share the sheet with {CLIENT_EMAIL}"
    assert steps["sheets"]["attempt"] == 1


async def test_a_missing_spreadsheet_is_fatal(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(READ_PATH, Reply.json({"error": {"code": 404}}, 404))

    _run_id, steps = await _run(owner, engine_harness, [_sheets(credential)])

    assert steps["sheets"]["error"]["error_class"] == "google_sheet_not_found"
    assert steps["sheets"]["attempt"] == 1


async def test_a_bad_request_is_fatal_with_googles_message(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(
        READ_PATH,
        Reply.json({"error": {"code": 400, "message": "Unable to parse range: Sheet1!A:"}}, 400),
    )

    _run_id, steps = await _run(owner, engine_harness, [_sheets(credential)])

    assert steps["sheets"]["error"]["error_class"] == "google_sheets_bad_request"
    assert steps["sheets"]["error"]["message"] == "Unable to parse range: Sheet1!A:"
    assert steps["sheets"]["attempt"] == 1


async def test_a_rate_limit_waits_for_retry_after_and_a_server_error_is_retried(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(
        READ_PATH,
        Reply(
            status=429,
            headers={"Content-Type": "application/json", "Retry-After": "7"},
            body=b'{"error": {"code": 429}}',
        ),
        Reply.text("unavailable", status=503),
        _values(["a"]),
    )

    run_id, _ = await _run(owner, engine_harness, [_sheets(credential)])
    assert (await _steps(owner, run_id))["sheets"]["status"] == "queued"
    db.advance_time(timedelta(minutes=1))
    await engine_harness.run_until_idle()
    db.advance_time(timedelta(minutes=1))
    await engine_harness.run_until_idle()

    step = (await _steps(owner, run_id))["sheets"]
    assert step["status"] == "succeeded", step
    assert step["attempt"] == 3


async def test_a_replay_from_the_append_reuses_the_recorded_append(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(
        APPEND_PATH, Reply.json({"updates": {"updatedRange": "Sheet1!A9:A9", "updatedRows": 1}})
    )
    scripted_http.script("/flaky", Reply.text("down", status=500), Reply.json({"ok": 1}))
    append = _sheets(credential, "append", operation="append_rows", values=[["once"]])
    flaky = node("after", "http", method="GET", url=scripted_http.url("/flaky"))
    flaky["retry"] = {"max_attempts": 1, "base_delay_s": 1, "max_delay_s": 1}
    workflow_id = await publish_workflow(
        owner, graph([append, flaky], [edge("e_af", "append", "after")])
    )
    started = await owner.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
    run_id = started.json()["id"]
    await engine_harness.run_until_idle()
    assert (await owner.get(f"{RUNS}/{run_id}")).json()["status"] == "failed"
    assert len(scripted_http.requests(APPEND_PATH)) == 1

    replay = await owner.post(f"{RUNS}/{run_id}/replay", json={"from_node_key": "append"})
    assert replay.status_code == 201, replay.text
    await engine_harness.run_until_idle()

    steps = await _steps(owner, replay.json()["id"])
    assert steps["append"]["status"] == "succeeded"
    assert steps["append"]["output"] == {"updated_range": "Sheet1!A9:A9", "updated_rows": 1}
    # The Step ran again, and it appended nothing: the Lineage's record was already done.
    assert len(scripted_http.requests(APPEND_PATH)) == 1


async def test_sheets_calls_are_paced_at_sixty_a_minute_per_credential(
    owner: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())
    scripted_http.script(READ_PATH, _values(["a"]))
    keys = [f"s{i:02d}" for i in range(61)]
    workflow_id = await publish_workflow(owner, graph([_sheets(credential, key) for key in keys]))
    started = await owner.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": {}})
    run_id = started.json()["id"]
    await engine_harness.run_until_idle()

    steps = await _steps(owner, run_id)
    assert [steps[key]["status"] for key in keys].count("succeeded") == 60
    assert [steps[key]["status"] for key in keys].count("queued") == 1
    assert len(scripted_http.requests(READ_PATH)) == 60

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()

    steps = await _steps(owner, run_id)
    assert all(steps[key]["status"] == "succeeded" for key in keys)
    assert len(scripted_http.requests(READ_PATH)) == 61


# ---- secrets and the credential form ---------------------------------------------------------


async def test_the_private_key_and_the_access_token_never_appear_in_anything_the_api_shows(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    pem = service_key[0]
    credential = await _service_credential(owner, scripted_http, pem)
    scripted_http.script(TOKEN_PATH, _token_reply())
    # The Sheets error echoes the token back, as a careless provider might.
    scripted_http.script(
        READ_PATH,
        Reply.json({"error": {"code": 400, "message": f"rejected token {ACCESS_TOKEN}"}}, 400),
    )

    run_id, steps = await _run(owner, engine_harness, [_sheets(credential)])

    assert steps["sheets"]["status"] == "failed"
    text = await _api_text(owner, run_id)
    assert ACCESS_TOKEN not in text
    body_line = pem.splitlines()[1]
    assert body_line not in text
    assert "BEGIN PRIVATE KEY" not in text


async def test_a_credential_of_another_kind_is_refused_before_any_request(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    created = await owner.post(
        CREDENTIALS,
        json={"name": "bearer", "kind": "bearer", "secret": {"token": "bearer-token-1"}},
    )
    assert created.status_code == 201, created.text

    _run_id, steps = await _run(owner, engine_harness, [_sheets(created.json()["id"])])

    assert steps["sheets"]["error"]["error_class"] == "credential_kind_mismatch"
    assert _token_requests(scripted_http) == []


async def test_an_invalid_spreadsheet_id_is_refused_before_any_request(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    spec = _sheets(credential, spreadsheet_id="../other/path")

    _run_id, steps = await _run(owner, engine_harness, [spec])

    assert steps["sheets"]["error"]["error_class"] == "invalid_spreadsheet_id"
    assert _token_requests(scripted_http) == []


async def test_append_rows_without_values_is_refused(
    owner: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    service_key: tuple[str, rsa.RSAPublicKey],
) -> None:
    credential = await _service_credential(owner, scripted_http, service_key[0])
    scripted_http.script(TOKEN_PATH, _token_reply())

    _run_id, steps = await _run(
        owner, engine_harness, [_sheets(credential, operation="append_rows")]
    )

    assert steps["sheets"]["error"]["error_class"] == "invalid_values"
    assert scripted_http.requests(APPEND_PATH) == []


async def test_a_key_file_that_is_not_a_service_account_is_refused_with_its_path(
    owner: AsyncClient, scripted_http: ScriptedHttpServer, service_key: tuple[str, rsa.RSAPublicKey]
) -> None:
    key = _key_json(service_key[0], scripted_http.url(TOKEN_PATH), type="authorized_user")

    response = await owner.post(
        CREDENTIALS,
        json={
            "name": "not-a-service-key",
            "kind": "google_service_account",
            "secret": {"key_json": key},
        },
    )

    assert response.status_code == 422, response.text
    assert "/secret/key_json" in response.text
    assert "service_account" in response.text


async def test_a_token_uri_other_than_googles_is_refused(
    owner: AsyncClient, scripted_http: ScriptedHttpServer, service_key: tuple[str, rsa.RSAPublicKey]
) -> None:
    key = _key_json(service_key[0], "https://attacker.example.com/token")

    response = await owner.post(
        CREDENTIALS,
        json={
            "name": "wrong-token-uri",
            "kind": "google_service_account",
            "secret": {"key_json": key},
        },
    )

    assert response.status_code == 422, response.text
    assert "/secret/key_json" in response.text


async def test_a_private_key_that_is_not_pem_is_refused(
    owner: AsyncClient, scripted_http: ScriptedHttpServer
) -> None:
    key = _key_json("not a key at all", scripted_http.url(TOKEN_PATH))

    response = await owner.post(
        CREDENTIALS,
        json={"name": "bad-pem", "kind": "google_service_account", "secret": {"key_json": key}},
    )

    assert response.status_code == 422, response.text
    assert "/secret/key_json" in response.text


async def test_the_key_field_is_a_multi_line_secret_in_the_kind_list(owner: AsyncClient) -> None:
    response = await owner.get("/api/v1/credential-kinds")

    assert response.status_code == 200, response.text
    kinds = {kind["kind"]: kind for kind in response.json()}
    fields = {field["name"]: field for field in kinds["google_service_account"]["fields"]}
    assert fields["key_json"]["secret"] is True
    assert fields["key_json"]["multiline"] is True
    assert fields["key_json"]["required"] is True
    assert fields["scopes"]["required"] is False
    assert fields["scopes"]["multiline"] is False
    assert kinds["bearer"]["fields"][0]["multiline"] is False


async def test_the_google_sheets_node_is_in_the_node_catalog(owner: AsyncClient) -> None:
    response = await owner.get("/api/v1/node-types")

    assert response.status_code == 200, response.text
    items = {(item["type"], item["type_version"]): item for item in response.json()}
    schema = items[("google_sheets", 1)]["config_schema"]
    assert {"operation", "credential_id", "spreadsheet_id", "range"} <= set(schema["properties"])
    assert "credential_id" in schema["required"]


def _b64_decode(part: str | bytes) -> bytes:
    raw = part.encode("ascii") if isinstance(part, str) else part
    return base64.urlsafe_b64decode(raw + b"=" * (-len(raw) % 4))
