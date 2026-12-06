"""Password reset, change password, log out everywhere and login throttling, through the HTTP API.

Cookie flows use an https:// client, because the session cookie is Secure. Time moves only
through db.advance_time, never sleeps.
"""

import re
from collections.abc import AsyncIterator
from datetime import timedelta

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from tests.harness.database import TestDatabase
from tests.harness.email import RecordingEmailSender

PASSWORD = "correct-horse-battery"
NEW_PASSWORD = "a-brand-new-passphrase"
EMAIL = "reset.user@example.test"
UNKNOWN_EMAIL = "nobody@example.test"
SIGNUP = "/api/v1/auth/signup"
LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"
LOGOUT = "/api/v1/auth/logout"
LOGOUT_ALL = "/api/v1/auth/logout-all"
RESET_REQUEST = "/api/v1/auth/password-reset/request"
RESET_CONFIRM = "/api/v1/auth/password-reset/confirm"
CHANGE_PASSWORD = "/api/v1/auth/change-password"
RESET_MESSAGE = "If that address has an account, we've sent a reset link."
WRONG_PASSWORD = "definitely-not-the-password"


@pytest_asyncio.fixture(loop_scope="function")
async def https_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Cookie-carrying client on https://, so the Secure session cookie is kept and sent."""
    async with _client(app) as client:
        yield client


def _client(app: FastAPI) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"X-Requested-With": "test"},
    )


async def _signup(client: AsyncClient, email: str = EMAIL) -> None:
    response = await client.post(SIGNUP, json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text


async def _request_reset(client: AsyncClient, email: str = EMAIL) -> None:
    response = await client.post(RESET_REQUEST, json={"email": email})
    assert response.status_code == 202, response.text


def _reset_token(outbox: RecordingEmailSender) -> str:
    match = re.search(r"token=([A-Za-z0-9_\-]+)", outbox.sent[-1].text)
    assert match is not None, "reset link with a token not found in the email"
    return match.group(1)


async def test_reset_request_answers_the_same_for_known_and_unknown_email(
    https_client: AsyncClient, email_outbox: RecordingEmailSender
) -> None:
    await _signup(https_client)
    sent_before = len(email_outbox.sent)

    known = await https_client.post(RESET_REQUEST, json={"email": EMAIL})
    unknown = await https_client.post(RESET_REQUEST, json={"email": UNKNOWN_EMAIL})

    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json() == {"status": RESET_MESSAGE}
    new_messages = email_outbox.sent[sent_before:]
    assert len(new_messages) == 1
    assert new_messages[0].to == EMAIL
    assert new_messages[0].category == "account"
    assert "/reset-password?token=" in new_messages[0].text


async def test_reset_token_sets_the_new_password_and_old_password_stops_working(
    https_client: AsyncClient, email_outbox: RecordingEmailSender
) -> None:
    await _signup(https_client)
    await https_client.post(LOGOUT)
    await _request_reset(https_client)
    token = _reset_token(email_outbox)

    response = await https_client.post(
        RESET_CONFIRM, json={"token": token, "new_password": NEW_PASSWORD}
    )

    assert response.status_code == 200
    new_login = await https_client.post(LOGIN, json={"email": EMAIL, "password": NEW_PASSWORD})
    assert new_login.status_code == 200
    await https_client.post(LOGOUT)
    old_login = await https_client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})
    assert old_login.status_code == 401
    assert old_login.json()["code"] == "invalid_credentials"


async def test_reset_token_works_once(
    https_client: AsyncClient, email_outbox: RecordingEmailSender
) -> None:
    await _signup(https_client)
    await _request_reset(https_client)
    token = _reset_token(email_outbox)
    first = await https_client.post(
        RESET_CONFIRM, json={"token": token, "new_password": NEW_PASSWORD}
    )
    assert first.status_code == 200

    second = await https_client.post(
        RESET_CONFIRM, json={"token": token, "new_password": "yet-another-passphrase"}
    )

    assert second.status_code == 400
    assert second.json()["code"] == "token_invalid"


async def test_reset_token_expires_after_thirty_minutes(
    https_client: AsyncClient, email_outbox: RecordingEmailSender, db: TestDatabase
) -> None:
    await _signup(https_client)
    await _request_reset(https_client)
    token = _reset_token(email_outbox)
    db.advance_time(timedelta(minutes=31))

    response = await https_client.post(
        RESET_CONFIRM, json={"token": token, "new_password": NEW_PASSWORD}
    )

    assert response.status_code == 400
    assert response.json()["code"] == "token_invalid"


async def test_reset_kills_every_session_of_the_user(
    app: FastAPI, https_client: AsyncClient, email_outbox: RecordingEmailSender
) -> None:
    await _signup(https_client)
    async with _client(app) as second:
        await second.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})
        assert (await https_client.get(ME)).status_code == 200
        assert (await second.get(ME)).status_code == 200
        await _request_reset(https_client)
        token = _reset_token(email_outbox)

        response = await https_client.post(
            RESET_CONFIRM, json={"token": token, "new_password": NEW_PASSWORD}
        )

        assert response.status_code == 200
        assert (await https_client.get(ME)).status_code == 401
        assert (await second.get(ME)).status_code == 401


async def test_change_password_logs_out_other_sessions_and_keeps_the_caller(
    app: FastAPI, https_client: AsyncClient
) -> None:
    await _signup(https_client)
    async with _client(app) as other:
        await other.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})

        wrong = await https_client.post(
            CHANGE_PASSWORD,
            json={"current_password": WRONG_PASSWORD, "new_password": NEW_PASSWORD},
        )
        assert wrong.status_code == 400
        assert wrong.json()["code"] == "invalid_credentials"
        assert (await https_client.get(ME)).status_code == 200

        response = await https_client.post(
            CHANGE_PASSWORD,
            json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        )

        assert response.status_code == 200
        assert response.json()["user"]["email"] == EMAIL
        assert (await other.get(ME)).status_code == 401
        assert (await https_client.get(ME)).status_code == 200


async def test_change_password_sets_the_new_password(https_client: AsyncClient) -> None:
    await _signup(https_client)

    response = await https_client.post(
        CHANGE_PASSWORD, json={"current_password": PASSWORD, "new_password": NEW_PASSWORD}
    )

    assert response.status_code == 200
    await https_client.post(LOGOUT)
    assert (
        await https_client.post(LOGIN, json={"email": EMAIL, "password": NEW_PASSWORD})
    ).status_code == 200


async def test_logout_all_ends_every_session(app: FastAPI, https_client: AsyncClient) -> None:
    await _signup(https_client)
    async with _client(app) as other:
        await other.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})

        response = await https_client.post(LOGOUT_ALL)

        assert response.status_code == 204
        assert (await https_client.get(ME)).status_code == 401
        assert (await other.get(ME)).status_code == 401


async def test_five_bad_logins_throttle_the_correct_password_too(
    https_client: AsyncClient,
) -> None:
    await _signup(https_client)
    await https_client.post(LOGOUT)
    for _ in range(5):
        attempt = await https_client.post(LOGIN, json={"email": EMAIL, "password": WRONG_PASSWORD})
        assert attempt.status_code == 401

    blocked = await https_client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})

    assert blocked.status_code == 429
    assert blocked.json()["code"] == "too_many_attempts"
    assert blocked.json()["title"] == "Too many login attempts. Try again later."
    assert blocked.headers["retry-after"] == "900"


async def test_throttle_retry_after_counts_down_to_the_oldest_failure(
    https_client: AsyncClient, db: TestDatabase
) -> None:
    await _signup(https_client)
    await https_client.post(LOGOUT)
    for _ in range(5):
        await https_client.post(LOGIN, json={"email": EMAIL, "password": WRONG_PASSWORD})
    db.advance_time(timedelta(minutes=5))

    blocked = await https_client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})

    assert blocked.status_code == 429
    assert blocked.headers["retry-after"] == "600"


async def test_throttle_is_per_email_and_not_affected_by_other_emails(
    https_client: AsyncClient,
) -> None:
    await _signup(https_client)
    await https_client.post(LOGOUT)
    for _ in range(5):
        await https_client.post(LOGIN, json={"email": EMAIL, "password": WRONG_PASSWORD})

    other = await https_client.post(
        LOGIN, json={"email": "someone.else@example.test", "password": WRONG_PASSWORD}
    )

    assert other.status_code == 401
    assert other.json()["code"] == "invalid_credentials"


async def test_throttle_lifts_after_fifteen_minutes(
    https_client: AsyncClient, db: TestDatabase
) -> None:
    await _signup(https_client)
    await https_client.post(LOGOUT)
    for _ in range(5):
        await https_client.post(LOGIN, json={"email": EMAIL, "password": WRONG_PASSWORD})
    assert (
        await https_client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})
    ).status_code == 429
    db.advance_time(timedelta(minutes=15))

    response = await https_client.post(LOGIN, json={"email": EMAIL, "password": PASSWORD})

    assert response.status_code == 200


async def test_unknown_email_throttles_the_same_way(https_client: AsyncClient) -> None:
    for _ in range(5):
        attempt = await https_client.post(
            LOGIN, json={"email": UNKNOWN_EMAIL, "password": WRONG_PASSWORD}
        )
        assert attempt.status_code == 401
        assert attempt.json()["code"] == "invalid_credentials"

    blocked = await https_client.post(
        LOGIN, json={"email": UNKNOWN_EMAIL, "password": WRONG_PASSWORD}
    )

    assert blocked.status_code == 429
    assert blocked.json()["code"] == "too_many_attempts"
    assert blocked.headers["retry-after"] == "900"
