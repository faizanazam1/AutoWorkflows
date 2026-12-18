"""The credential API: write-only secrets, role gates, the in-use delete guard, and audit diffs.

SECRET is a value the tests put into credentials. The tests search every response body, every
audit row and the stored ciphertext for it, so a leak through any of them fails here.
"""

import json
import uuid
from typing import Any

import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy import text

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.workflows import graph, node, publish_workflow

CREDENTIALS = "/api/v1/credentials"
SECRET = "sk-live-VERY-SECRET-9f8e7d"


@pytest_asyncio.fixture(loop_scope="function")
async def owner_ws(workspace_factory: WorkspaceFactory) -> uuid.UUID:
    ws = await workspace_factory.create()
    return ws.id


@pytest_asyncio.fixture(loop_scope="function")
async def owner(owner_ws: uuid.UUID, as_workspace: AsWorkspace) -> AsyncClient:
    return await as_workspace(owner_ws, "owner")


async def _audit_rows(db: TestDatabase) -> list[tuple[str, str]]:
    async with db.owner_engine.connect() as conn:
        rows = (
            await conn.execute(text("SELECT action, diff::text FROM audit_log ORDER BY id"))
        ).all()
    return [(row[0], row[1]) for row in rows]


async def _create(client: AsyncClient, name: str = "stripe") -> dict[str, Any]:
    body = {"name": name, "kind": "bearer", "secret": {"token": SECRET}}
    response = await client.post(CREDENTIALS, json=body)
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def test_create_returns_metadata_and_never_the_secret(owner: AsyncClient) -> None:
    response = await owner.post(
        CREDENTIALS, json={"name": "stripe", "kind": "bearer", "secret": {"token": SECRET}}
    )

    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"id", "name", "kind", "display_value", "created_at", "updated_at"}
    assert body["kind"] == "bearer"
    assert SECRET not in response.text


async def test_no_response_or_audit_row_or_stored_column_holds_the_secret(
    owner: AsyncClient, db: TestDatabase
) -> None:
    created = await _create(owner)
    await owner.put(f"{CREDENTIALS}/{created['id']}", json={"secret": {"token": SECRET + "-2"}})
    listing = await owner.get(CREDENTIALS)
    single = await owner.get(f"{CREDENTIALS}/{created['id']}")
    await owner.delete(f"{CREDENTIALS}/{created['id']}")

    for response in (listing, single):
        assert SECRET not in response.text
        assert "token" not in response.text
    for _action, diff in await _audit_rows(db):
        assert SECRET not in diff
    async with db.owner_engine.connect() as conn:
        stored = (await conn.execute(text("SELECT ciphertext::text FROM credentials"))).scalars()
        assert all(SECRET not in value for value in stored)


async def test_the_secret_is_stored_encrypted_under_the_first_key(
    owner: AsyncClient, db: TestDatabase
) -> None:
    created = await _create(owner)

    async with db.owner_engine.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT key_version, length(nonce), ciphertext FROM credentials WHERE id = :id"
                ),
                {"id": uuid.UUID(created["id"])},
            )
        ).one()
    assert row[0] == "v1"
    assert row[1] == 12
    assert SECRET.encode() not in bytes(row[2])


async def test_a_secret_that_does_not_match_its_kind_is_refused_without_echoing_it(
    owner: AsyncClient,
) -> None:
    response = await owner.post(
        CREDENTIALS, json={"name": "bad", "kind": "basic", "secret": {"token": SECRET}}
    )

    assert response.status_code == 422
    assert response.json()["code"] == "secret_invalid"
    assert SECRET not in response.text


async def test_a_discord_url_must_be_a_discord_webhook(owner: AsyncClient) -> None:
    refused = await owner.post(
        CREDENTIALS,
        json={
            "name": "hook",
            "kind": "discord_webhook",
            "secret": {"url": "https://evil.example/api/webhooks/1/abcdefgh"},
        },
    )
    accepted = await owner.post(
        CREDENTIALS,
        json={
            "name": "hook",
            "kind": "discord_webhook",
            "secret": {"url": "https://discord.com/api/webhooks/123456/abcdefgh_-1"},
        },
    )

    assert refused.status_code == 422
    assert "evil.example" not in refused.text
    assert accepted.status_code == 201


async def test_a_name_is_unique_within_the_workspace(owner: AsyncClient) -> None:
    await _create(owner, name="dup")

    response = await owner.post(
        CREDENTIALS, json={"name": "dup", "kind": "bearer", "secret": {"token": SECRET}}
    )

    assert response.status_code == 409
    assert response.json()["code"] == "name_taken"


async def test_get_lists_the_workflows_that_use_the_credential(
    owner: AsyncClient, owner_ws: uuid.UUID
) -> None:
    created = await _create(owner)
    await publish_workflow(
        owner,
        graph([node("fetch", "http", url="http://api.test/x", credential_id=created["id"])]),
        name="Uses the key",
    )

    response = await owner.get(f"{CREDENTIALS}/{created['id']}")

    assert response.status_code == 200
    assert [item["name"] for item in response.json()["used_by"]] == ["Uses the key"]


async def test_a_webhook_trigger_signing_with_the_credential_counts_as_a_use(
    owner: AsyncClient,
) -> None:
    created = await _create(owner)
    workflow_id = await publish_workflow(owner, graph([node("noop")]), name="Signed hook")
    trigger = await owner.post(
        f"/api/v1/workflows/{workflow_id}/triggers",
        json={
            "kind": "webhook",
            "config": {"hmac": {"credential_id": created["id"], "header": "X-Signature"}},
        },
    )
    assert trigger.status_code == 201, trigger.text
    path = f"{CREDENTIALS}/{created['id']}"

    assert (await owner.get(path)).json()["used_by"] == [
        {"workflow_id": workflow_id, "name": "Signed hook"}
    ]
    refused = await owner.delete(path)
    assert refused.status_code == 409
    assert refused.json()["used_by"] == [{"workflow_id": workflow_id, "name": "Signed hook"}]


async def test_deleting_a_credential_in_use_needs_confirmation(owner: AsyncClient) -> None:
    created = await _create(owner)
    workflow_id = await publish_workflow(
        owner,
        graph([node("fetch", "http", url="http://api.test/x", credential_id=created["id"])]),
        name="Uses the key",
    )
    path = f"{CREDENTIALS}/{created['id']}"

    refused = await owner.delete(path)
    assert refused.status_code == 409
    assert refused.json()["code"] == "credential_in_use"
    assert refused.json()["used_by"] == [{"workflow_id": workflow_id, "name": "Uses the key"}]
    assert (await owner.get(path)).status_code == 200

    deleted = await owner.delete(f"{path}?confirm=true")
    assert deleted.status_code == 204
    assert (await owner.get(path)).status_code == 404


async def test_an_unused_credential_deletes_without_confirmation(owner: AsyncClient) -> None:
    created = await _create(owner)

    assert (await owner.delete(f"{CREDENTIALS}/{created['id']}")).status_code == 204


async def test_audit_records_each_change_without_secret_values(
    owner: AsyncClient, db: TestDatabase
) -> None:
    created = await _create(owner, name="audited")
    path = f"{CREDENTIALS}/{created['id']}"
    await owner.put(path, json={"name": "renamed", "secret": {"token": SECRET + "-new"}})
    await owner.delete(path)

    rows = await _audit_rows(db)
    actions = [action for action, _diff in rows]
    assert actions == ["credential.created", "credential.updated", "credential.deleted"]
    created_diff = json.loads(rows[0][1])
    assert created_diff == {"name": "audited", "kind": "bearer"}
    updated_diff = json.loads(rows[1][1])
    assert updated_diff["name"] == {"from": "audited", "to": "renamed"}
    assert updated_diff["secret"] == "rotated"
    for _action, diff in rows:
        assert SECRET not in diff
        assert SECRET + "-new" not in diff


async def test_another_workspace_cannot_see_or_change_the_credential(
    owner: AsyncClient, workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> None:
    created = await _create(owner)
    other = await workspace_factory.create()
    stranger = await as_workspace(other.id, "owner")

    assert (await stranger.get(f"{CREDENTIALS}/{created['id']}")).status_code == 404
    assert (await stranger.delete(f"{CREDENTIALS}/{created['id']}")).status_code == 404


SMTP = {"host": "smtp.example.org", "port": "587", "username": "mailer", "password": SECRET}


async def _create_smtp(client: AsyncClient, name: str = "mail") -> dict[str, Any]:
    response = await client.post(CREDENTIALS, json={"name": name, "kind": "smtp", "secret": SMTP})
    assert response.status_code == 201, response.text
    created: dict[str, Any] = response.json()
    return created


async def test_create_stores_the_display_value_and_list_and_get_return_it(
    owner: AsyncClient,
) -> None:
    created = await _create_smtp(owner)

    assert created["display_value"] == "mailer@smtp.example.org:587"
    listing = (await owner.get(CREDENTIALS)).json()["items"]
    assert [item["display_value"] for item in listing] == ["mailer@smtp.example.org:587"]
    single = await owner.get(f"{CREDENTIALS}/{created['id']}")
    assert single.json()["display_value"] == "mailer@smtp.example.org:587"
    assert SECRET not in single.text


async def test_a_kind_with_a_secret_only_has_a_null_display_value(owner: AsyncClient) -> None:
    created = await _create(owner)

    assert created["display_value"] is None
    assert (await owner.get(f"{CREDENTIALS}/{created['id']}")).json()["display_value"] is None


async def test_a_rename_keeps_the_display_value_and_a_new_secret_replaces_it(
    owner: AsyncClient,
) -> None:
    created = await _create_smtp(owner)
    url = f"{CREDENTIALS}/{created['id']}"

    renamed = await owner.put(url, json={"name": "outgoing mail"})
    assert renamed.json()["display_value"] == "mailer@smtp.example.org:587"

    replaced = await owner.put(
        url, json={"secret": {**SMTP, "host": "mail.example.net", "port": "25"}}
    )
    assert replaced.json()["display_value"] == "mailer@mail.example.net:25"
    assert (await owner.get(url)).json()["display_value"] == "mailer@mail.example.net:25"


async def test_a_credential_saved_before_the_column_shows_null_until_its_secret_is_replaced(
    owner: AsyncClient, db: TestDatabase
) -> None:
    created = await _create_smtp(owner)
    url = f"{CREDENTIALS}/{created['id']}"
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE credentials SET display_value = NULL WHERE id = :id"),
            {"id": uuid.UUID(created["id"])},
        )

    assert (await owner.get(url)).json()["display_value"] is None
    assert (await owner.get(CREDENTIALS)).json()["items"][0]["display_value"] is None

    await owner.put(url, json={"secret": SMTP})
    assert (await owner.get(url)).json()["display_value"] == "mailer@smtp.example.org:587"
