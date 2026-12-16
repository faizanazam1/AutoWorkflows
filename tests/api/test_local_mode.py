"""Local mode: no accounts, one hidden Workspace, and the browser-safety rules.

Everything goes through the HTTP API, with the app's own local Workspace (`app_client`).
"""

from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from autoworkflows.api.app import create_app
from autoworkflows.infra.settings import Settings
from tests.harness.database import TestDatabase
from tests.harness.workflows import graph, node, publish_workflow

API = "/api/v1"
REPO_ROOT = Path(__file__).resolve().parents[2]


async def _workspace_count(db: TestDatabase) -> int:
    async with db.owner_engine.connect() as conn:
        return int((await conn.execute(text("SELECT count(*) FROM workspaces"))).scalar_one())


# ---- no accounts -----------------------------------------------------------------------------


async def test_a_fresh_start_creates_one_workspace_on_the_first_request(
    app_client: AsyncClient, db: TestDatabase
) -> None:
    assert await _workspace_count(db) == 0

    response = await app_client.get(f"{API}/workspace")

    assert response.status_code == 200, response.text
    assert await _workspace_count(db) == 1
    for _ in range(3):
        assert (await app_client.get(f"{API}/workflows")).status_code == 200
    assert await _workspace_count(db) == 1


async def test_a_request_needs_no_cookie_key_or_login(app_client: AsyncClient) -> None:
    created = await app_client.post(f"{API}/workflows", json={"name": "Mine"})

    assert created.status_code == 201, created.text
    listed = await app_client.get(f"{API}/workflows")
    assert [item["name"] for item in listed.json()["items"]] == ["Mine"]


async def test_cookies_and_authorization_headers_change_nothing(app_client: AsyncClient) -> None:
    response = await app_client.get(
        f"{API}/workflows",
        headers={"Authorization": "Bearer aw_live_deadbeef_nope", "Cookie": "aw_session=junk"},
    )

    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/auth/signup"),
        ("POST", "/auth/login"),
        ("POST", "/auth/logout"),
        ("POST", "/auth/guest"),
        ("POST", "/auth/verify-email"),
        ("POST", "/auth/password-reset"),
        ("GET", "/auth/me"),
        ("GET", "/api-keys"),
        ("POST", "/api-keys"),
    ],
)
async def test_the_identity_routes_are_gone(
    app_client: AsyncClient, method: str, path: str
) -> None:
    response = await app_client.request(method, f"{API}{path}", json={})

    assert response.status_code in (404, 405), response.text


async def test_the_workspace_has_no_kind_and_no_roles(app_client: AsyncClient) -> None:
    body = (await app_client.get(f"{API}/workspace")).json()

    assert set(body) == {"id", "name", "settings"}


# ---- audit and approvals record "local" ------------------------------------------------------


async def test_audit_rows_record_local_as_the_actor(app_client: AsyncClient) -> None:
    await app_client.patch(f"{API}/workspace", json={"name": "Renamed"})

    items = (await app_client.get(f"{API}/audit-log")).json()["items"]

    assert [item["actor"] for item in items] == ["local"]


# ---- Host allowlist --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "host",
    [
        "localhost",
        "localhost:8000",
        "127.0.0.1",
        "127.0.0.1:5173",
        "[::1]",
        "[::1]:8000",
        "LOCALHOST",
    ],
)
async def test_local_host_names_reach_the_api_and_the_spa(
    app_client: AsyncClient, host: str
) -> None:
    api = await app_client.get(f"{API}/workflows", headers={"Host": host})
    spa = await app_client.get("/", headers={"Host": host})

    assert api.status_code == 200, api.text
    assert spa.status_code == 200


@pytest.mark.parametrize(
    "host", ["evil.example", "evil.example:8000", "localhost.evil.example", "10.0.0.5", "[::2]"]
)
async def test_any_other_host_is_refused_on_the_api_and_the_spa(
    app_client: AsyncClient, host: str
) -> None:
    for path in (f"{API}/workflows", f"{API}/health", "/", "/workflows/some-client-route"):
        response = await app_client.get(path, headers={"Host": host})

        assert response.status_code == 403, (path, response.text)
        assert response.headers["content-type"].startswith("application/problem+json")
        assert response.json()["code"] == "host_not_allowed"
    refused_write = await app_client.post(
        f"{API}/workflows", json={"name": "x"}, headers={"Host": host}
    )
    assert refused_write.status_code == 403
    assert (await app_client.get(f"{API}/workflows")).json()["items"] == []


async def test_a_host_named_in_the_setting_is_allowed(settings: Settings, db: TestDatabase) -> None:
    app: FastAPI = create_app(
        settings.model_copy(update={"aw_allowed_hosts": " MyBox.local , 10.0.0.5 "}),
        db.api_engine,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://mybox.local:8000",
        headers={"X-Requested-With": "test"},
    ) as client:
        assert (await client.get(f"{API}/workflows")).status_code == 200
        assert (
            await client.get(f"{API}/workflows", headers={"Host": "10.0.0.5"})
        ).status_code == 200
        other = await client.get(f"{API}/workflows", headers={"Host": "evil.example"})
        assert other.status_code == 403


async def test_webhook_and_resume_urls_work_under_any_host(app_client: AsyncClient) -> None:
    # An unknown token is a 404 from the webhook code itself, not a 403 from the Host guard.
    for path in ("/hooks/no-such-token", "/hooks/resume/no-such-token"):
        response = await app_client.post(path, json={}, headers={"Host": "abc123.tunnel.example"})

        assert response.status_code == 404, (path, response.text)
        assert response.json()["code"] != "host_not_allowed"


async def test_a_webhook_starts_a_run_when_called_from_another_host(
    app_client: AsyncClient,
) -> None:
    workflow_id = await publish_workflow(app_client, graph([node("e", "test.echo")]))
    assert (await app_client.post(f"{API}/workflows/{workflow_id}/enable")).status_code == 200
    trigger = (
        await app_client.post(
            f"{API}/workflows/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
        )
    ).json()
    token = trigger["url"].rsplit("/", 1)[1]

    response = await app_client.post(
        f"/hooks/{token}", json={"a": 1}, headers={"Host": "abc123.tunnel.example"}
    )

    assert response.status_code == 202, response.text


# ---- CSRF header and CORS --------------------------------------------------------------------


async def test_a_write_without_the_custom_header_is_refused(app: FastAPI, db: TestDatabase) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as bare:
        refused = await bare.post(f"{API}/workflows", json={"name": "x"})
        read = await bare.get(f"{API}/workflows")
        allowed = await bare.post(
            f"{API}/workflows", json={"name": "x"}, headers={"X-Requested-With": "test"}
        )

    assert refused.status_code == 403
    assert refused.json()["code"] == "csrf_header_missing"
    assert read.status_code == 200
    assert allowed.status_code == 201


async def test_a_bearer_header_no_longer_skips_the_custom_header_rule(
    app: FastAPI,
) -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as bare:
        response = await bare.post(
            f"{API}/workflows", json={"name": "x"}, headers={"Authorization": "Bearer abc"}
        )

    assert response.status_code == 403
    assert response.json()["code"] == "csrf_header_missing"


async def test_the_api_sends_no_cors_headers(app_client: AsyncClient) -> None:
    origin = {"Origin": "https://evil.example"}
    simple = await app_client.get(f"{API}/workflows", headers=origin)
    preflight = await app_client.options(
        f"{API}/workflows",
        headers={
            **origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-requested-with,content-type",
        },
    )

    for response in (simple, preflight):
        assert not [name for name in response.headers if name.lower().startswith("access-control-")]
    # The preflight is not approved: nothing answers it with 2xx.
    assert preflight.status_code >= 400


# ---- the container publishes the app on loopback only ----------------------------------------


def test_compose_publishes_the_app_on_loopback_only() -> None:
    compose = (REPO_ROOT / "docker-compose.yml").read_text()
    app_block = compose.split("\n  app:\n", 1)[1].split("\n\n", 1)[0]

    assert '"127.0.0.1:8000:8000"' in app_block
    assert '- "8000:8000"' not in app_block


def test_the_image_does_not_trust_forwarded_addresses() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()

    assert "forwarded-allow-ips" not in dockerfile
    assert "proxy-headers" not in dockerfile
