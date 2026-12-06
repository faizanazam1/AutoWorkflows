"""Webhook HMAC verification (ticket 35): GitHub, Stripe, Slack and Shopify style signatures,
bad and missing signatures, stale timestamps, sha1, and the save-time checks on the config.

Everything goes through the HTTP API: triggers are created with the management API, deliveries
are POSTed to /hooks/{token}, and the expected signatures are computed in the test with the
standard library, independently of the code under test.
"""

import base64
import hashlib
import hmac
import json
import uuid
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from httpx import AsyncClient, Response

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
CREDENTIALS = "/api/v1/credentials"
SECRET = "whsec_test_signing_secret"
TOLERANCE_SECONDS = 300


def _echo_graph() -> dict[str, Any]:
    return graph([node("e", "test.echo")])


def _path(url: str) -> str:
    return urlsplit(url).path


async def _credential(owner: AsyncClient, kind: str = "bearer", value: str = SECRET) -> str:
    secret: dict[str, str] = (
        {"token": value} if kind == "bearer" else {"header_name": "X-Key", "value": value}
    )
    response = await owner.post(
        CREDENTIALS,
        json={"name": f"signing-{uuid.uuid4().hex[:8]}", "kind": kind, "secret": secret},
    )
    assert response.status_code == 201, response.text
    credential_id: str = response.json()["id"]
    return credential_id


async def _hmac_trigger(owner: AsyncClient, hmac_config: dict[str, Any]) -> tuple[str, str]:
    """A live Workflow with one webhook Trigger that verifies `hmac_config` against a fresh
    bearer credential holding SECRET. Returns (workflow_id, delivery path)."""
    workflow_id = await publish_workflow(owner, _echo_graph(), name="Signed")
    enabled = await owner.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert enabled.status_code == 200, enabled.text
    credential_id = await _credential(owner)
    created = await owner.post(
        f"{WORKFLOWS}/{workflow_id}/triggers",
        json={
            "kind": "webhook",
            "config": {"hmac": {"credential_id": credential_id, **hmac_config}},
        },
    )
    assert created.status_code == 201, created.text
    return workflow_id, _path(created.json()["url"])


async def _deliver(
    app_client: AsyncClient, path: str, body: bytes, headers: dict[str, str] | None = None
) -> Response:
    return await app_client.post(
        path, content=body, headers={"content-type": "application/json", **(headers or {})}
    )


async def _run_count(owner: AsyncClient, workflow_id: str) -> int:
    response = await owner.get(f"{WORKFLOWS}/{workflow_id}/runs")
    assert response.status_code == 200, response.text
    count: int = len(response.json()["items"])
    return count


def _hex(algorithm: str, key: str, message: bytes) -> str:
    return hmac.new(key.encode(), message, getattr(hashlib, algorithm)).hexdigest()


def _b64(algorithm: str, key: str, message: bytes) -> str:
    digest = hmac.new(key.encode(), message, getattr(hashlib, algorithm)).digest()
    return base64.b64encode(digest).decode()


def _assert_refused(response: Response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.headers["content-type"].startswith("application/problem+json")
    assert response.json()["code"] == code


GITHUB = {"header": "X-Hub-Signature-256", "prefix": "sha256=", "encoding": "hex"}
SHOPIFY = {"header": "X-Shopify-Hmac-Sha256", "encoding": "base64"}


# ---- GitHub, Stripe, Slack and Shopify styles --------------------------------------------


async def test_github_style_sha256_hex_with_prefix_is_accepted(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, app_client: AsyncClient
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(owner, GITHUB)
    body = b'{"action":"opened","number":7}'
    signature = "sha256=" + _hex("sha256", SECRET, body)

    response = await _deliver(app_client, path, body, {"X-Hub-Signature-256": signature})

    assert response.status_code == 202, response.text
    assert await _run_count(owner, workflow_id) == 1


async def test_github_style_wrong_secret_is_refused_and_starts_no_run(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, app_client: AsyncClient
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(owner, GITHUB)
    body = b'{"action":"opened"}'
    forged = "sha256=" + _hex("sha256", "some-other-secret", body)

    response = await _deliver(app_client, path, body, {"X-Hub-Signature-256": forged})

    _assert_refused(response, 401, "invalid_signature")
    assert _hex("sha256", SECRET, body) not in response.text
    assert await _run_count(owner, workflow_id) == 0


async def test_a_tampered_body_fails_the_signature(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, app_client: AsyncClient
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(owner, GITHUB)
    signed_body = b'{"amount":1}'
    signature = "sha256=" + _hex("sha256", SECRET, signed_body)

    response = await _deliver(
        app_client, path, b'{"amount":1000}', {"X-Hub-Signature-256": signature}
    )

    _assert_refused(response, 401, "invalid_signature")
    assert await _run_count(owner, workflow_id) == 0


async def test_a_missing_signature_header_is_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, app_client: AsyncClient
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(owner, GITHUB)

    response = await _deliver(app_client, path, b"{}")

    _assert_refused(response, 401, "invalid_signature")
    assert await _run_count(owner, workflow_id) == 0


async def test_a_signature_without_the_expected_prefix_is_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, app_client: AsyncClient
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    _, path = await _hmac_trigger(owner, GITHUB)
    body = b"{}"

    response = await _deliver(
        app_client, path, body, {"X-Hub-Signature-256": _hex("sha256", SECRET, body)}
    )

    _assert_refused(response, 401, "invalid_signature")


async def test_stripe_style_signature_over_timestamp_dot_body_is_accepted(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    db: TestDatabase,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(
        owner, {"header": "Stripe-Signature", "scheme": "stripe"}
    )
    body = b'{"type":"charge.succeeded"}'
    ts = int(db.clock.now().timestamp())
    good = _hex("sha256", SECRET, f"{ts}.".encode() + body)
    # Stripe sends several v1 entries during secret rotation; any one that matches is enough.
    header = f"t={ts},v1=" + "0" * 64 + f",v1={good},v0=ignored"

    response = await _deliver(app_client, path, body, {"Stripe-Signature": header})

    assert response.status_code == 202, response.text
    assert await _run_count(owner, workflow_id) == 1


async def test_stripe_style_signature_with_a_stale_timestamp_is_refused(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    db: TestDatabase,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(
        owner, {"header": "Stripe-Signature", "scheme": "stripe"}
    )
    body = b"{}"
    ts = int(db.clock.now().timestamp()) - 600
    header = f"t={ts},v1={_hex('sha256', SECRET, f'{ts}.'.encode() + body)}"

    response = await _deliver(app_client, path, body, {"Stripe-Signature": header})

    _assert_refused(response, 401, "stale_timestamp")
    assert await _run_count(owner, workflow_id) == 0


async def test_slack_style_signature_over_v0_timestamp_body_is_accepted(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    db: TestDatabase,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(
        owner,
        {
            "header": "X-Slack-Signature",
            "scheme": "slack",
            "timestamp_header": "X-Slack-Request-Timestamp",
        },
    )
    body = b"token=abc&command=%2Fdeploy"
    ts = int(db.clock.now().timestamp())
    signature = "v0=" + _hex("sha256", SECRET, f"v0:{ts}:".encode() + body)

    response = await _deliver(
        app_client,
        path,
        body,
        {
            "content-type": "application/x-www-form-urlencoded",
            "X-Slack-Signature": signature,
            "X-Slack-Request-Timestamp": str(ts),
        },
    )

    assert response.status_code == 202, response.text
    assert await _run_count(owner, workflow_id) == 1


async def test_slack_style_signature_with_a_stale_timestamp_is_refused(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    db: TestDatabase,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    _, path = await _hmac_trigger(
        owner,
        {
            "header": "X-Slack-Signature",
            "scheme": "slack",
            "timestamp_header": "X-Slack-Request-Timestamp",
        },
    )
    body = b"{}"
    ts = int(db.clock.now().timestamp()) - 3600
    signature = "v0=" + _hex("sha256", SECRET, f"v0:{ts}:".encode() + body)

    response = await _deliver(
        app_client,
        path,
        body,
        {"X-Slack-Signature": signature, "X-Slack-Request-Timestamp": str(ts)},
    )

    _assert_refused(response, 401, "stale_timestamp")


async def test_shopify_style_base64_signature_is_accepted_and_a_bad_one_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, app_client: AsyncClient
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(owner, SHOPIFY)
    body = b'{"id":450789469}'

    good = await _deliver(
        app_client, path, body, {"X-Shopify-Hmac-Sha256": _b64("sha256", SECRET, body)}
    )
    assert good.status_code == 202, good.text

    bad = await _deliver(
        app_client,
        path,
        body,
        {"X-Shopify-Hmac-Sha256": _b64("sha256", "wrong-secret", body)},
    )
    _assert_refused(bad, 401, "invalid_signature")
    assert await _run_count(owner, workflow_id) == 1


# ---- generic options: sha1, timestamp header, tolerance --------------------------------------


async def test_sha1_hex_signature_is_accepted_and_a_sha256_one_is_refused(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, app_client: AsyncClient
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(
        owner, {"header": "X-Signature", "algorithm": "sha1", "encoding": "hex"}
    )
    body = b'{"legacy":true}'

    wrong_algorithm = await _deliver(
        app_client, path, body, {"X-Signature": _hex("sha256", SECRET, body)}
    )
    _assert_refused(wrong_algorithm, 401, "invalid_signature")

    good = await _deliver(app_client, path, body, {"X-Signature": _hex("sha1", SECRET, body)})
    assert good.status_code == 202, good.text


async def test_timestamp_and_body_signature_within_tolerance_is_accepted_at_the_boundary(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    db: TestDatabase,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(
        owner,
        {
            "header": "X-Sig",
            "encoding": "base64",
            "timestamp_header": "X-Timestamp",
            "signed_payload": "timestamp_body",
        },
    )
    body = b"{}"
    ts = int(db.clock.now().timestamp()) - TOLERANCE_SECONDS
    signature = _b64("sha256", SECRET, f"{ts}.".encode() + body)

    response = await _deliver(app_client, path, body, {"X-Sig": signature, "X-Timestamp": str(ts)})

    assert response.status_code == 202, response.text


async def test_a_signed_timestamp_that_ages_out_while_the_clock_moves_is_stale(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    db: TestDatabase,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(
        owner,
        {
            "header": "X-Sig",
            "encoding": "base64",
            "timestamp_header": "X-Timestamp",
            "signed_payload": "timestamp_body",
        },
    )
    body = b'{"ok":1}'
    ts = int(db.clock.now().timestamp())
    signature = _b64("sha256", SECRET, f"{ts}.".encode() + body)
    headers = {"X-Sig": signature, "X-Timestamp": str(ts)}

    db.advance_time(timedelta(seconds=TOLERANCE_SECONDS + 1))
    stale = await _deliver(app_client, path, body, headers)

    _assert_refused(stale, 401, "stale_timestamp")
    assert await _run_count(owner, workflow_id) == 0


async def test_a_timestamp_in_the_future_beyond_tolerance_is_stale(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    app_client: AsyncClient,
    db: TestDatabase,
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    _, path = await _hmac_trigger(
        owner,
        {
            "header": "X-Sig",
            "encoding": "base64",
            "timestamp_header": "X-Timestamp",
            "signed_payload": "timestamp_body",
        },
    )
    body = b"{}"
    ts = int(db.clock.now().timestamp()) + TOLERANCE_SECONDS + 1
    signature = _b64("sha256", SECRET, f"{ts}.".encode() + body)

    response = await _deliver(app_client, path, body, {"X-Sig": signature, "X-Timestamp": str(ts)})

    _assert_refused(response, 401, "stale_timestamp")


async def test_a_non_numeric_timestamp_is_an_invalid_signature(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, app_client: AsyncClient
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    _, path = await _hmac_trigger(
        owner,
        {"header": "X-Sig", "encoding": "base64", "timestamp_header": "X-Timestamp"},
    )
    body = b"{}"

    response = await _deliver(
        app_client,
        path,
        body,
        {"X-Sig": _b64("sha256", SECRET, body), "X-Timestamp": "yesterday"},
    )

    _assert_refused(response, 401, "invalid_signature")


# ---- ordering and cleanup ---------------------------------------------------------------------


async def test_a_refused_delivery_does_not_record_its_idempotency_key(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, app_client: AsyncClient
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id, path = await _hmac_trigger(owner, GITHUB)
    body = b'{"delivery":"abc"}'
    key = {"Idempotency-Key": "delivery-abc"}

    refused = await _deliver(
        app_client,
        path,
        body,
        {**key, "X-Hub-Signature-256": "sha256=" + "0" * 64},
    )
    _assert_refused(refused, 401, "invalid_signature")

    accepted = await _deliver(
        app_client,
        path,
        body,
        {**key, "X-Hub-Signature-256": "sha256=" + _hex("sha256", SECRET, body)},
    )
    assert accepted.status_code == 202, accepted.text
    assert await _run_count(owner, workflow_id) == 1


async def test_the_signature_is_checked_before_the_body_is_parsed(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, app_client: AsyncClient
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    _, path = await _hmac_trigger(owner, GITHUB)

    response = await _deliver(app_client, path, b"{not json", {"X-Hub-Signature-256": "sha256=00"})

    _assert_refused(response, 401, "invalid_signature")


async def test_deleting_the_signing_credential_fails_closed(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace, app_client: AsyncClient
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(owner, _echo_graph(), name="Orphaned")
    assert (await owner.post(f"{WORKFLOWS}/{workflow_id}/enable")).status_code == 200
    credential_id = await _credential(owner)
    created = await owner.post(
        f"{WORKFLOWS}/{workflow_id}/triggers",
        json={
            "kind": "webhook",
            "config": {"hmac": {"credential_id": credential_id, **GITHUB}},
        },
    )
    path = _path(created.json()["url"])
    assert (await owner.delete(f"{CREDENTIALS}/{credential_id}?confirm=true")).status_code == 204

    body = b"{}"
    response = await _deliver(
        app_client, path, body, {"X-Hub-Signature-256": "sha256=" + _hex("sha256", SECRET, body)}
    )

    _assert_refused(response, 401, "invalid_signature")
    assert await _run_count(owner, workflow_id) == 0


# ---- save-time validation and tenancy ---------------------------------------------------------


async def _create_trigger(owner: AsyncClient, workflow_id: str, config: dict[str, Any]) -> Response:
    return await owner.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": config}
    )


async def _invalid_hmac(
    owner: AsyncClient, hmac_config: dict[str, Any], *, field: str | None = None
) -> dict[str, Any]:
    workflow_id = await publish_workflow(owner, _echo_graph(), name="Bad config")
    response = await _create_trigger(owner, workflow_id, {"hmac": hmac_config})
    assert response.status_code == 422, response.text
    problem: dict[str, Any] = response.json()
    assert problem["code"] == "invalid_trigger_config"
    if field is not None:
        paths = [error["path"] for error in problem["errors"]]
        assert any(field in path for path in paths), paths
    return problem


async def test_a_config_naming_a_missing_credential_is_refused_on_save(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")

    await _invalid_hmac(
        owner,
        {"credential_id": str(uuid.uuid4()), **GITHUB},
        field="credential_id",
    )


async def test_the_signing_credential_must_be_a_bearer_credential(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    header_credential = await _credential(owner, kind="header", value="some-secret")

    await _invalid_hmac(
        owner, {"credential_id": header_credential, **GITHUB}, field="credential_id"
    )


async def test_a_credential_from_another_workspace_is_refused_on_save(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    other = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    other_owner = await as_workspace(other.id, "owner")
    foreign = await _credential(other_owner)

    await _invalid_hmac(owner, {"credential_id": foreign, **GITHUB}, field="credential_id")


async def test_malformed_hmac_settings_are_refused_on_save(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    credential_id = await _credential(owner)

    await _invalid_hmac(
        owner, {"credential_id": credential_id, "header": "X-Sig", "algorithm": "md5"}
    )
    await _invalid_hmac(
        owner,
        {"credential_id": credential_id, "header": "X-Sig", "signed_payload": "timestamp_body"},
    )
    await _invalid_hmac(
        owner,
        {
            "credential_id": credential_id,
            "header": "Stripe-Signature",
            "scheme": "stripe",
            "prefix": "v1=",
        },
    )
    await _invalid_hmac(
        owner,
        {"credential_id": credential_id, "header": "X-Slack-Signature", "scheme": "slack"},
    )
    await _invalid_hmac(owner, {"credential_id": credential_id, "header": "bad header name"})
    await _invalid_hmac(owner, {"credential_id": credential_id, "header": "X-Sig", "unknown": 1})


async def test_a_trigger_update_that_adds_a_bad_hmac_is_refused_and_changes_nothing(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(owner, _echo_graph(), name="Patched")
    created = await _create_trigger(owner, workflow_id, {})
    assert created.status_code == 201, created.text
    trigger = created.json()

    patched = await owner.patch(
        f"/api/v1/triggers/{trigger['id']}",
        json={"config": {"hmac": {"credential_id": str(uuid.uuid4()), **GITHUB}}},
    )

    assert patched.status_code == 422, patched.text
    assert patched.json()["code"] == "invalid_trigger_config"
    current = (await owner.get(f"{WORKFLOWS}/{workflow_id}/triggers")).json()["items"][0]
    assert current["config"] == trigger["config"]


async def test_a_valid_hmac_config_is_stored_and_listed_without_any_secret(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    ws = await workspace_factory.create()
    owner = await as_workspace(ws.id, "owner")
    workflow_id = await publish_workflow(owner, _echo_graph(), name="Listed")
    credential_id = await _credential(owner)

    created = await _create_trigger(
        owner, workflow_id, {"hmac": {"credential_id": credential_id, **GITHUB}}
    )

    assert created.status_code == 201, created.text
    stored = created.json()["config"]["hmac"]
    assert stored["credential_id"] == credential_id
    assert stored["header"] == "X-Hub-Signature-256"
    assert stored["algorithm"] == "sha256"
    assert stored["encoding"] == "hex"
    assert SECRET not in json.dumps(created.json())
    listed = (await owner.get(f"{WORKFLOWS}/{workflow_id}/triggers")).json()["items"]
    assert SECRET not in json.dumps(listed)
