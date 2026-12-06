"""API keys through the HTTP API: create, use, revoke, and the rules around them.

Sessions log in through the auth API on an https:// client (the session cookie is Secure). Keys
are used from a plain client with no X-Requested-With header, which proves the CSRF exemption
for Bearer requests. The only database read is the secret_hash check the spec allows.
"""

import hashlib
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from autoworkflows.infra.schema import api_keys
from tests.harness.database import TestDatabase

PASSWORD = "correct-horse-battery"
SIGNUP = "/api/v1/auth/signup"
ME = "/api/v1/auth/me"
WORKSPACE = "/api/v1/workspace"
API_KEYS = "/api/v1/api-keys"
WORKFLOWS = "/api/v1/workflows"
AUDIT = "/api/v1/audit-log"
KEY_PREFIX = "aw_live_"


@asynccontextmanager
async def _https_client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    """Session client: cookies kept, X-Requested-With on every request (CSRF header)."""
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"X-Requested-With": "test"},
    ) as client:
        yield client


@asynccontextmanager
async def _key_client(app: FastAPI, key: str) -> AsyncIterator[AsyncClient]:
    """API-key client: Bearer only, no X-Requested-With and no cookies."""
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="https://test",
        headers={"Authorization": f"Bearer {key}"},
    ) as client:
        yield client


@pytest_asyncio.fixture(loop_scope="function")
async def owner_a(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with _https_client(app) as client:
        await _signup_and_workspace(client, "owner-a@example.test")
        yield client


@pytest_asyncio.fixture(loop_scope="function")
async def owner_b(app: FastAPI) -> AsyncIterator[AsyncClient]:
    async with _https_client(app) as client:
        await _signup_and_workspace(client, "owner-b@example.test")
        yield client


async def _signup_and_workspace(client: AsyncClient, email: str) -> str:
    response = await client.post(SIGNUP, json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text
    workspace = await client.get(WORKSPACE)
    assert workspace.status_code == 200, workspace.text
    return str(workspace.json()["id"])


async def _create_key(client: AsyncClient, name: str, role: str) -> dict[str, Any]:
    response = await client.post(API_KEYS, json={"name": name, "role": role})
    assert response.status_code == 201, response.text
    return response.json()


async def _workflow_names(client: AsyncClient) -> list[str]:
    response = await client.get(WORKFLOWS)
    assert response.status_code == 200, response.text
    return [item["name"] for item in response.json()["items"]]


async def test_create_returns_the_full_key_once_and_list_never_does(
    owner_a: AsyncClient, db: TestDatabase
) -> None:
    created = await _create_key(owner_a, "CI script", "editor")

    key = created["key"]
    assert key.startswith(KEY_PREFIX)
    assert created["prefix"] == key.split("_", 3)[2]
    assert created["role"] == "editor"
    assert created["name"] == "CI script"
    assert set(created) == {"id", "name", "prefix", "role", "created_at", "key"}

    listed = await owner_a.get(API_KEYS)
    assert listed.status_code == 200
    items = listed.json()["items"]
    assert len(items) == 1
    assert set(items[0]) == {
        "id",
        "name",
        "prefix",
        "role",
        "created_at",
        "last_used_at",
        "revoked_at",
    }
    assert key not in listed.text
    assert items[0]["id"] == created["id"]


async def test_database_holds_only_the_sha256_of_the_key(
    owner_a: AsyncClient, db: TestDatabase
) -> None:
    created = await _create_key(owner_a, "Hash check", "viewer")
    key = created["key"]

    async with db.owner_engine.connect() as conn:
        row = (
            await conn.execute(select(api_keys).where(api_keys.c.id == uuid.UUID(created["id"])))
        ).one()

    assert bytes(row.secret_hash) == hashlib.sha256(key.encode("utf-8")).digest()
    assert key not in " ".join(str(value) for value in row._mapping.values())


async def test_editor_key_creates_a_workflow_and_viewer_key_cannot(
    app: FastAPI, owner_a: AsyncClient
) -> None:
    editor = await _create_key(owner_a, "Editor", "editor")
    viewer = await _create_key(owner_a, "Viewer", "viewer")

    async with _key_client(app, editor["key"]) as client:
        created = await client.post(WORKFLOWS, json={"name": "From a script"})
    assert created.status_code == 201, created.text

    async with _key_client(app, viewer["key"]) as client:
        refused = await client.post(WORKFLOWS, json={"name": "Not allowed"})
        read = await client.get(WORKFLOWS)
    assert refused.status_code == 403
    assert read.status_code == 200
    assert "From a script" in [item["name"] for item in read.json()["items"]]


async def test_key_acts_only_in_its_own_workspace(
    app: FastAPI, owner_a: AsyncClient, owner_b: AsyncClient
) -> None:
    created_b = await owner_b.post(WORKFLOWS, json={"name": "Owned by B"})
    assert created_b.status_code == 201
    workflow_b_id = created_b.json()["id"]
    key_a = await _create_key(owner_a, "A only", "editor")

    async with _key_client(app, key_a["key"]) as client:
        foreign = await client.get(f"{WORKFLOWS}/{workflow_b_id}")
        names = await _workflow_names(client)

    assert foreign.status_code == 404
    assert "Owned by B" not in names


async def test_revoked_key_is_rejected_immediately(app: FastAPI, owner_a: AsyncClient) -> None:
    created = await _create_key(owner_a, "Short lived", "editor")
    async with _key_client(app, created["key"]) as client:
        assert (await client.get(WORKFLOWS)).status_code == 200

    revoked = await owner_a.delete(f"{API_KEYS}/{created['id']}")
    assert revoked.status_code == 204

    async with _key_client(app, created["key"]) as client:
        response = await client.get(WORKFLOWS)
    assert response.status_code == 401
    assert response.json()["code"] == "unauthenticated"


async def test_revoke_is_idempotent_and_listed_with_revoked_at(
    owner_a: AsyncClient,
) -> None:
    created = await _create_key(owner_a, "Twice", "viewer")

    assert (await owner_a.delete(f"{API_KEYS}/{created['id']}")).status_code == 204
    assert (await owner_a.delete(f"{API_KEYS}/{created['id']}")).status_code == 204

    items = (await owner_a.get(API_KEYS)).json()["items"]
    assert items[0]["revoked_at"] is not None
    actions = [entry["action"] for entry in (await owner_a.get(AUDIT)).json()["items"]]
    assert actions.count("api_key.revoked") == 1


async def test_revoke_unknown_key_is_not_found(owner_a: AsyncClient) -> None:
    response = await owner_a.delete(f"{API_KEYS}/{uuid.uuid4()}")
    assert response.status_code == 404


async def test_wrong_secret_with_valid_prefix_is_rejected(
    app: FastAPI, owner_a: AsyncClient
) -> None:
    created = await _create_key(owner_a, "Real", "editor")
    forged = f"{KEY_PREFIX}{created['prefix']}_{'x' * 43}"

    async with _key_client(app, forged) as client:
        response = await client.get(WORKFLOWS)

    assert response.status_code == 401
    assert response.json()["code"] == "unauthenticated"


async def test_garbage_bearer_values_are_rejected(app: FastAPI) -> None:
    for token in (
        "garbage",
        "aw_live_nothex_secret",
        "aw_test_0123abcd_secret",
        "aw_live_0123abcd_",
    ):
        async with _key_client(app, token) as client:
            response = await client.get(WORKFLOWS)
        assert response.status_code == 401, token
        assert response.json()["code"] == "unauthenticated"


async def test_api_key_is_refused_on_auth_routes(app: FastAPI, owner_a: AsyncClient) -> None:
    created = await _create_key(owner_a, "No login", "editor")

    async with _key_client(app, created["key"]) as client:
        response = await client.get(ME)

    assert response.status_code == 401


async def test_api_key_cannot_create_api_keys(app: FastAPI, owner_a: AsyncClient) -> None:
    created = await _create_key(owner_a, "Editor only", "editor")

    async with _key_client(app, created["key"]) as client:
        response = await client.post(API_KEYS, json={"name": "Escalate", "role": "editor"})

    assert response.status_code in (401, 403)
    assert len((await owner_a.get(API_KEYS)).json()["items"]) == 1


async def test_key_use_records_last_used_at(app: FastAPI, owner_a: AsyncClient) -> None:
    created = await _create_key(owner_a, "Used", "viewer")
    assert (await owner_a.get(API_KEYS)).json()["items"][0]["last_used_at"] is None

    async with _key_client(app, created["key"]) as client:
        assert (await client.get(WORKFLOWS)).status_code == 200

    assert (await owner_a.get(API_KEYS)).json()["items"][0]["last_used_at"] is not None


async def test_create_and_revoke_are_audited(owner_a: AsyncClient) -> None:
    created = await _create_key(owner_a, "Audited", "editor")
    await owner_a.delete(f"{API_KEYS}/{created['id']}")

    items = (await owner_a.get(AUDIT)).json()["items"]
    by_action = {entry["action"]: entry for entry in items}
    created_entry = by_action["api_key.created"]
    assert created_entry["target_type"] == "api_key"
    assert created_entry["target_id"] == created["id"]
    assert created_entry["diff"] == {"name": "Audited", "role": "editor"}
    assert created_entry["actor_user_id"] is not None
    assert created_entry["actor_api_key_id"] is None
    revoked_entry = by_action["api_key.revoked"]
    assert revoked_entry["target_id"] == created["id"]
    assert revoked_entry["actor_api_key_id"] is None


async def test_key_cannot_read_the_audit_log(app: FastAPI, owner_a: AsyncClient) -> None:
    created = await _create_key(owner_a, "Reader", "editor")

    async with _key_client(app, created["key"]) as client:
        response = await client.get(AUDIT)

    assert response.status_code == 403
