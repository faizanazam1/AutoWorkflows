"""Per-user mode on the hosted preview (ADR-0017): each Cloudflare Access email has its own
Workspace, created on its first request, and sees only its own things.

The app runs with AW_PROXY_SECRET, AW_ACCESS_TEAM_DOMAIN and AW_ACCESS_AUD set, and with a verifier
whose certs endpoint is stubbed (tests/harness/access.py). Each client sends what the Pages
Function forwards: the proxy secret, the CSRF header and the Access token of one email. Everything
goes through the HTTP API; the engine is driven with run_until_idle.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest_asyncio
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text

from autoworkflows.api.app import create_app
from autoworkflows.infra.settings import Settings
from autoworkflows.infra.tenancy import LOCAL_WORKSPACE_ID, workspace_id_for_email
from autoworkflows.nodes.registry import NodeRegistry
from tests.api.test_sse import read_until_end, serving
from tests.harness.access import AUDIENCE, TEAM_DOMAIN, TOKEN_HEADER, AccessKeys
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

API = "/api/v1"
PROXY_SECRET = "s3cret-from-render"
ADA = "ada@example.com"
GRACE = "grace@example.com"


def _hosted(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "aw_proxy_secret": SecretStr(PROXY_SECRET),
            "aw_access_team_domain": TEAM_DOMAIN,
            "aw_access_aud": AUDIENCE,
        }
    )


@pytest_asyncio.fixture(loop_scope="function")
async def access_keys() -> AccessKeys:
    return AccessKeys()


@pytest_asyncio.fixture(loop_scope="function")
async def hosted_app(
    settings: Settings, db: TestDatabase, node_registry: NodeRegistry, access_keys: AccessKeys
) -> FastAPI:
    return create_app(
        _hosted(settings),
        db.api_engine,
        node_registry=node_registry,
        access_verifier=access_keys.verifier(),
    )


def _headers(keys: AccessKeys, email: str | None) -> dict[str, str]:
    headers = {"X-Requested-With": "test", "X-AW-Proxy-Secret": PROXY_SECRET}
    if email is not None:
        headers[TOKEN_HEADER] = keys.token(email)
    return headers


@pytest_asyncio.fixture(loop_scope="function")
async def clients(
    hosted_app: FastAPI, access_keys: AccessKeys
) -> AsyncIterator[dict[str, AsyncClient]]:
    """One client per person, plus "nobody" with the proxy secret and no Access token."""
    made = {
        who: AsyncClient(
            transport=ASGITransport(app=hosted_app),
            base_url="http://localhost",
            headers=_headers(access_keys, email),
        )
        for who, email in (("ada", ADA), ("grace", GRACE), ("nobody", None))
    }
    try:
        yield made
    finally:
        for client in made.values():
            await client.aclose()


async def _workspaces(db: TestDatabase) -> list[tuple[uuid.UUID, str | None]]:
    async with db.owner_engine.connect() as conn:
        rows = await conn.execute(text("SELECT id, owner_email FROM workspaces ORDER BY id"))
        return [(row[0], row[1]) for row in rows]


async def _names(client: AsyncClient, path: str) -> list[str]:
    response = await client.get(f"{API}{path}")
    assert response.status_code == 200, response.text
    return sorted(item["name"] for item in response.json()["items"])


async def _start_run(client: AsyncClient | httpx.AsyncClient, name: str) -> str:
    draft = graph([node("a", output="A"), node("b", output="B")], [edge("e_ab", "a", "b")])
    workflow_id = await publish_workflow(client, draft, name=name)  # type: ignore[arg-type]
    response = await client.post(f"{API}/workflows/{workflow_id}/runs", json={"payload": {}})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


# ---- one Workspace per email ----------------------------------------------------------------


async def test_the_first_request_of_an_email_creates_its_workspace(
    clients: dict[str, AsyncClient], db: TestDatabase
) -> None:
    response = await clients["ada"].get(f"{API}/workspace")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(workspace_id_for_email(ADA))
    assert body["name"] == ADA
    for _ in range(3):
        assert (await clients["ada"].get(f"{API}/workflows")).status_code == 200
    assert await _workspaces(db) == [(workspace_id_for_email(ADA), ADA)]


async def test_the_email_is_matched_in_lower_case(
    hosted_app: FastAPI, access_keys: AccessKeys, db: TestDatabase
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=hosted_app),
        base_url="http://localhost",
        headers=_headers(access_keys, "Ada@Example.COM"),
    ) as shouty:
        workspace = (await shouty.get(f"{API}/workspace")).json()

    assert workspace["id"] == str(workspace_id_for_email(ADA))
    assert await _workspaces(db) == [(workspace_id_for_email(ADA), ADA)]


async def test_concurrent_first_requests_create_one_workspace(
    settings: Settings,
    db: TestDatabase,
    node_registry: NodeRegistry,
    access_keys: AccessKeys,
) -> None:
    # Separate app instances, so no per-process cache hides the race: as two Render instances.
    apps = [
        create_app(
            _hosted(settings),
            db.api_engine,
            node_registry=node_registry,
            access_verifier=access_keys.verifier(),
        )
        for _ in range(8)
    ]
    clients = [
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://localhost",
            headers=_headers(access_keys, ADA),
        )
        for app in apps
    ]
    try:
        responses = await asyncio.gather(*(c.get(f"{API}/workspace") for c in clients))
    finally:
        for client in clients:
            await client.aclose()

    assert [r.status_code for r in responses] == [200] * len(apps)
    assert {r.json()["id"] for r in responses} == {str(workspace_id_for_email(ADA))}
    assert await _workspaces(db) == [(workspace_id_for_email(ADA), ADA)]


async def test_two_emails_see_only_their_own_workflows_and_credentials(
    clients: dict[str, AsyncClient],
) -> None:
    ada, grace = clients["ada"], clients["grace"]
    for client, who in ((ada, "ada"), (grace, "grace")):
        made = await client.post(f"{API}/workflows", json={"name": f"{who}'s workflow"})
        assert made.status_code == 201, made.text
        secret = {"name": f"{who}'s key", "kind": "bearer", "secret": {"token": f"tok-{who}"}}
        cred = await client.post(f"{API}/credentials", json=secret)
        assert cred.status_code == 201, cred.text

    assert await _names(ada, "/workflows") == ["ada's workflow"]
    assert await _names(grace, "/workflows") == ["grace's workflow"]
    assert await _names(ada, "/credentials") == ["ada's key"]
    assert await _names(grace, "/credentials") == ["grace's key"]
    grace_cred = (await grace.get(f"{API}/credentials")).json()["items"][0]["id"]
    assert (await ada.get(f"{API}/credentials/{grace_cred}")).status_code == 404
    assert (await ada.delete(f"{API}/credentials/{grace_cred}")).status_code == 404


async def test_starters_import_and_export_stay_in_the_callers_workspace(
    clients: dict[str, AsyncClient],
) -> None:
    ada, grace = clients["ada"], clients["grace"]
    starter = (await ada.get(f"{API}/starters")).json()[0]
    created = await ada.post(f"{API}/starters/{starter['key']}/workflows")
    assert created.status_code == 201, created.text
    workflow_id = created.json()["id"]

    exported = await ada.get(f"{API}/workflows/{workflow_id}/export")
    assert exported.status_code == 200, exported.text
    assert (await grace.get(f"{API}/workflows/{workflow_id}/export")).status_code == 404
    document = exported.json()
    imported = await grace.post(f"{API}/workflows/import", json=document)
    assert imported.status_code == 201, imported.text

    ada_names = await _names(ada, "/workflows")
    grace_names = await _names(grace, "/workflows")
    assert grace_names == [document["name"]]
    assert document["name"] in ada_names
    assert imported.json()["id"] != workflow_id


async def test_the_run_list_and_the_live_stream_belong_to_their_email(
    hosted_app: FastAPI, access_keys: AccessKeys, engine_harness: EngineHarness
) -> None:
    async with serving(hosted_app) as base:
        ada = httpx.AsyncClient(base_url=base, headers=_headers(access_keys, ADA), timeout=10)
        grace = httpx.AsyncClient(base_url=base, headers=_headers(access_keys, GRACE), timeout=10)
        async with ada, grace:
            ada_run = await _start_run(ada, "ada's")
            grace_run = await _start_run(grace, "grace's")
            await engine_harness.run_until_idle()

            ada_runs = (await ada.get(f"{API}/runs")).json()["items"]
            grace_runs = (await grace.get(f"{API}/runs")).json()["items"]
            assert [r["id"] for r in ada_runs] == [ada_run]
            assert [r["id"] for r in grace_runs] == [grace_run]

            async with ada.stream("GET", f"{API}/runs/{ada_run}/stream") as response:
                assert response.status_code == 200
                frames = await read_until_end(response.aiter_lines())
            assert frames[-1]["event"] == "end"
            async with grace.stream("GET", f"{API}/runs/{ada_run}/stream") as response:
                await response.aread()
                assert response.status_code == 404
            assert (await grace.get(f"{API}/runs/{ada_run}")).status_code == 404


async def test_the_email_is_the_actor_in_audit_rows_and_approval_decisions(
    clients: dict[str, AsyncClient], engine_harness: EngineHarness
) -> None:
    ada, grace = clients["ada"], clients["grace"]
    draft = graph(
        [node("gate", "approval"), node("shipped", output="shipped")],
        [edge("e_ok", "gate", "shipped", port="approved")],
    )
    workflow_id = await publish_workflow(ada, draft)
    started = await ada.post(f"{API}/workflows/{workflow_id}/runs", json={})
    assert started.status_code == 201, started.text
    await engine_harness.run_until_idle()
    pending = (await ada.get(f"{API}/approvals", params={"status": "pending"})).json()["items"]
    assert len(pending) == 1
    assert (await grace.get(f"{API}/approvals", params={"status": "pending"})).json()["items"] == []
    refused = await grace.post(
        f"{API}/approvals/{pending[0]['id']}/decision", json={"decision": "approve"}
    )
    assert refused.status_code == 404

    decided = await ada.post(
        f"{API}/approvals/{pending[0]['id']}/decision", json={"decision": "approve"}
    )

    assert decided.status_code == 200, decided.text
    assert decided.json()["decided_by"] == ADA
    audit = (await ada.get(f"{API}/audit-log")).json()["items"]
    assert audit and {item["actor"] for item in audit} == {ADA}
    assert "approval.decided" in {item["action"] for item in audit}
    assert (await grace.get(f"{API}/audit-log")).json()["items"] == []


# ---- refused without a valid token ----------------------------------------------------------


async def test_a_request_without_a_valid_token_is_refused(
    clients: dict[str, AsyncClient], access_keys: AccessKeys, db: TestDatabase
) -> None:
    nobody = clients["nobody"]
    expired = access_keys.token(ADA, exp=1)
    attempts = [
        await nobody.get(f"{API}/workflows"),
        await nobody.post(f"{API}/workflows", json={"name": "x"}),
        await nobody.get(f"{API}/workflows", headers={"Cf-Access-Authenticated-User-Email": ADA}),
        await nobody.get(f"{API}/workflows", headers={TOKEN_HEADER: expired}),
        await nobody.get(f"{API}/workflows", headers={TOKEN_HEADER: "junk"}),
    ]

    for response in attempts:
        assert response.status_code == 401, response.text
        assert response.headers["content-type"].startswith("application/problem+json")
        assert response.json()["code"] in ("access_token_missing", "access_token_invalid")
    assert await _workspaces(db) == []


async def test_the_proxy_secret_is_still_checked_before_the_token(
    hosted_app: FastAPI, access_keys: AccessKeys
) -> None:
    async with AsyncClient(
        transport=ASGITransport(app=hosted_app), base_url="http://localhost"
    ) as direct:
        response = await direct.get(
            f"{API}/workflows",
            headers={"X-Requested-With": "test", TOKEN_HEADER: access_keys.token(ADA)},
        )

    assert response.status_code == 403
    assert response.json()["code"] == "proxy_secret_missing"


async def test_the_health_check_needs_no_token(clients: dict[str, AsyncClient]) -> None:
    response = await clients["nobody"].get(f"{API}/health")

    assert response.status_code == 200, response.text


# ---- webhooks still work, in the owner's Workspace ------------------------------------------


async def test_a_webhook_without_a_token_starts_a_run_in_its_owners_workspace(
    clients: dict[str, AsyncClient], engine_harness: EngineHarness
) -> None:
    ada, grace, nobody = clients["ada"], clients["grace"], clients["nobody"]
    workflow_id = await publish_workflow(ada, graph([node("e", "test.echo")]))
    assert (await ada.post(f"{API}/workflows/{workflow_id}/enable")).status_code == 200
    trigger = await ada.post(
        f"{API}/workflows/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
    )
    assert trigger.status_code == 201, trigger.text
    token = trigger.json()["url"].rsplit("/", 1)[1]

    hooked = await nobody.post(f"/hooks/{token}", json={"a": 1})
    unknown = await nobody.post("/hooks/resume/no-such-token", json={})
    await engine_harness.run_until_idle()

    assert hooked.status_code == 202, hooked.text
    assert unknown.status_code == 404
    runs: list[dict[str, Any]] = (await ada.get(f"{API}/runs")).json()["items"]
    assert [r["id"] for r in runs] == [hooked.json()["run_id"]]
    assert (await grace.get(f"{API}/runs")).json()["items"] == []


# ---- the local Workspace's rows stay where they are -----------------------------------------


async def test_rows_in_the_local_workspace_belong_to_no_signed_in_person(
    app_client: AsyncClient, clients: dict[str, AsyncClient], db: TestDatabase
) -> None:
    made = await app_client.post(f"{API}/workflows", json={"name": "Made before per-user mode"})
    assert made.status_code == 201, made.text

    assert await _names(clients["ada"], "/workflows") == []
    assert await _names(clients["grace"], "/workflows") == []
    owners = dict(await _workspaces(db))
    assert owners[LOCAL_WORKSPACE_ID] is None
    assert owners[workspace_id_for_email(ADA)] == ADA
