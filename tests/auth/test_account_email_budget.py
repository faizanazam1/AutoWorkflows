"""Account email keeps its reserved share of the platform budget (spec "Email": 50 a day).

Sign-up and the other account flows send through the same budget as Workflow email. Once the
account share of the day is used, the request is refused with 429 and nothing is sent, so the
Workflow share can never take the sign-up emails away.
"""

from collections.abc import AsyncIterator

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from tests.harness.database import TestDatabase
from tests.harness.email import RecordingEmailSender

SIGNUP = "/api/v1/auth/signup"
PASSWORD = "correct horse battery"


@pytest_asyncio.fixture(loop_scope="function")
async def https_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Cookie-carrying client on https://, as in the other auth tests."""
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"X-Requested-With": "test"},
    ) as client:
        yield client


async def _use_up_account_share(db: TestDatabase, count: int) -> None:
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO platform_usage_counters (metric, window_start, count) "
                "VALUES ('account_emails', "
                "date_trunc('day', app_now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC', :count)"
            ),
            {"count": count},
        )


async def test_sign_up_is_refused_once_the_account_share_is_used_up(
    db: TestDatabase,
    https_client: AsyncClient,
    email_outbox: RecordingEmailSender,
) -> None:
    await _use_up_account_share(db, 50)

    response = await https_client.post(
        SIGNUP, json={"email": "late@example.test", "password": PASSWORD}
    )

    assert response.status_code == 429
    assert response.json()["code"] == "quota_exceeded"
    assert "platform_account_emails" in response.json()["detail"]
    assert email_outbox.sent == []


async def test_sign_up_is_allowed_while_the_account_share_has_room(
    db: TestDatabase,
    https_client: AsyncClient,
    email_outbox: RecordingEmailSender,
) -> None:
    await _use_up_account_share(db, 49)

    response = await https_client.post(
        SIGNUP, json={"email": "early@example.test", "password": PASSWORD}
    )

    assert response.status_code == 201, response.text
    assert len(email_outbox.sent) == 1
