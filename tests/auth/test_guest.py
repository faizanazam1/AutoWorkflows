"""Guest Workspaces: creation, activity tracking, claiming by sign-up, and the email send target.

Through the HTTP API only, except for the `verified_send_target` helper test (no API uses it
yet). Cookie flows use an https:// client, because the session cookie is Secure.
"""

import re
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from autoworkflows.infra.email_targets import verified_send_target
from autoworkflows.infra.tenancy import tenant_transaction
from tests.harness.database import TestDatabase
from tests.harness.email import RecordingEmailSender

PASSWORD = "correct-horse-battery"
EMAIL = "guest.claimer@example.test"
GUEST = "/api/v1/auth/guest"
SIGNUP = "/api/v1/auth/signup"
LOGIN = "/api/v1/auth/login"
LOGOUT = "/api/v1/auth/logout"
ME = "/api/v1/auth/me"
VERIFY = "/api/v1/auth/verify-email"
RESEND = "/api/v1/auth/resend-verification"
CHANGE_PASSWORD = "/api/v1/auth/change-password"
WORKFLOWS = "/api/v1/workflows"


@pytest_asyncio.fixture(loop_scope="function")
async def https_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Cookie-carrying client on https://, so the Secure session cookie is kept and sent."""
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"X-Requested-With": "test"},
    ) as client:
        yield client


@pytest_asyncio.fixture(loop_scope="function")
async def second_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """A second cookie jar, for a second browser."""
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"X-Requested-With": "test"},
    ) as client:
        yield client


def _verification_token(outbox: RecordingEmailSender) -> str:
    match = re.search(r"token=([A-Za-z0-9_\-]+)", outbox.sent[-1].text)
    assert match is not None, "verification link with a token not found in the email"
    return match.group(1)


async def _start_guest(client: AsyncClient) -> dict[str, Any]:
    response = await client.post(GUEST)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_guest_creates_guest_workspace_and_session(https_client: AsyncClient) -> None:
    response = await https_client.post(GUEST)

    assert response.status_code == 201
    body = response.json()
    assert body["user"]["email"] is None
    assert body["user"]["is_guest"] is True
    assert body["user"]["email_verified"] is False
    assert body["workspace"]["name"] == "Demo Workspace"
    assert body["workspace"]["kind"] == "guest"
    assert body["role"] == "owner"
    assert "aw_session" in https_client.cookies

    me = await https_client.get(ME)
    assert me.status_code == 200
    assert me.json() == body


async def test_each_guest_request_creates_a_distinct_workspace(
    https_client: AsyncClient, second_client: AsyncClient
) -> None:
    first = await _start_guest(https_client)
    second = await _start_guest(second_client)

    assert first["workspace"]["id"] != second["workspace"]["id"]
    assert first["user"]["id"] != second["user"]["id"]


async def test_guest_activity_moves_last_activity_forward(
    https_client: AsyncClient, db: TestDatabase
) -> None:
    created_at = db.clock.now()
    await _start_guest(https_client)

    db.advance_time(timedelta(hours=2))
    me = await https_client.get(ME)

    assert me.status_code == 200
    last_activity = me.json()["workspace"]["last_activity_at"]
    assert datetime.fromisoformat(last_activity) == created_at + timedelta(hours=2)


async def test_claim_keeps_the_workspace_and_its_data(
    https_client: AsyncClient, email_outbox: RecordingEmailSender
) -> None:
    guest = await _start_guest(https_client)
    guest_ws_id = guest["workspace"]["id"]
    created = await https_client.post(WORKFLOWS, json={"name": "Kept flow"})
    assert created.status_code == 201, created.text

    response = await https_client.post(SIGNUP, json={"email": EMAIL, "password": PASSWORD})

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["workspace"]["id"] == guest_ws_id
    assert body["workspace"]["kind"] == "normal"
    assert body["user"]["is_guest"] is False
    assert body["user"]["email"] == EMAIL
    assert body["user"]["email_verified"] is False
    assert body["role"] == "owner"
    assert len(email_outbox.sent) == 1
    assert email_outbox.sent[0].to == EMAIL
    assert "verify-email?token=" in email_outbox.sent[0].text

    me = await https_client.get(ME)
    assert me.json() == body

    listed = await https_client.get(WORKFLOWS)
    assert listed.status_code == 200
    # The guest's own Workflow and the sample Workflows all survive the claim.
    names = {item["name"] for item in listed.json()["items"]}
    assert "Kept flow" in names
    assert "Hello, world" in names

    # The claimed account can verify its email, and later logs into the same Workspace.
    verified = await https_client.post(VERIFY, json={"token": _verification_token(email_outbox)})
    assert verified.json() == {"email_verified": True}
    await https_client.post(LOGOUT)
    login = await https_client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})
    assert login.status_code == 200, login.text
    assert login.json()["workspace"]["id"] == guest_ws_id
    assert login.json()["user"]["email_verified"] is True


async def test_claim_with_a_taken_email_is_refused_and_the_guest_stays(
    https_client: AsyncClient, second_client: AsyncClient
) -> None:
    taken = await second_client.post(SIGNUP, json={"email": EMAIL, "password": PASSWORD})
    assert taken.status_code == 201, taken.text
    guest = await _start_guest(https_client)

    response = await https_client.post(SIGNUP, json={"email": EMAIL, "password": PASSWORD})

    assert response.status_code == 409
    assert response.json()["code"] == "email_taken"
    me = await https_client.get(ME)
    assert me.status_code == 200
    assert me.json()["user"]["is_guest"] is True
    assert me.json()["user"]["email"] is None
    assert me.json()["workspace"]["kind"] == "guest"
    assert me.json()["workspace"]["id"] == guest["workspace"]["id"]


async def test_guest_cannot_change_password_or_resend_verification(
    https_client: AsyncClient,
) -> None:
    await _start_guest(https_client)

    change = await https_client.post(
        CHANGE_PASSWORD,
        json={"current_password": PASSWORD, "new_password": "another-password-1"},
    )
    resend = await https_client.post(RESEND)

    assert change.status_code == 409
    assert change.json()["code"] == "guest_account"
    assert resend.status_code == 409
    assert resend.json()["code"] == "guest_account"


async def test_verified_send_target_is_none_for_a_guest_workspace(
    https_client: AsyncClient, db: TestDatabase
) -> None:
    guest = await _start_guest(https_client)
    ws_id = uuid.UUID(guest["workspace"]["id"])

    async with tenant_transaction(db.api_engine, ws_id) as conn:
        target = await verified_send_target(conn, ws_id)

    assert target is None


async def test_verified_send_target_needs_a_verified_owner_email(
    https_client: AsyncClient, db: TestDatabase, email_outbox: RecordingEmailSender
) -> None:
    guest = await _start_guest(https_client)
    ws_id = uuid.UUID(guest["workspace"]["id"])
    await https_client.post(SIGNUP, json={"email": EMAIL, "password": PASSWORD})

    async with tenant_transaction(db.api_engine, ws_id) as conn:
        unverified = await verified_send_target(conn, ws_id)
    assert unverified is None

    await https_client.post(VERIFY, json={"token": _verification_token(email_outbox)})

    async with tenant_transaction(db.api_engine, ws_id) as conn:
        verified = await verified_send_target(conn, ws_id)
    assert verified == EMAIL
