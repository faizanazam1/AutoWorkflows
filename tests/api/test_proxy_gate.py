"""The hosted preview's proxy gate (ADR-0016): only requests carrying the Pages Function's secret.

The middleware is exercised on its own, around a stub app, so these tests need no database.
"""

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.types import Receive, Scope, Send

from autoworkflows.api.proxy_gate import ProxySecretMiddleware

SECRET = "s3cret-from-render"


async def _ok_app(scope: Scope, receive: Receive, send: Send) -> None:
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def _client() -> AsyncClient:
    app = ProxySecretMiddleware(_ok_app, secret=SECRET)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://aw.onrender.com")


async def test_a_request_with_the_secret_reaches_the_app() -> None:
    async with _client() as client:
        response = await client.get("/api/v1/workflows", headers={"X-AW-Proxy-Secret": SECRET})

    assert response.status_code == 200


@pytest.mark.parametrize("headers", [{}, {"X-AW-Proxy-Secret": "wrong"}, {"X-AW-Proxy-Secret": ""}])
async def test_api_and_spa_requests_without_the_secret_are_refused(headers: dict[str, str]) -> None:
    async with _client() as client:
        api = await client.get("/api/v1/workflows", headers=headers)
        spa = await client.get("/", headers=headers)

    assert api.status_code == 403
    assert api.json()["code"] == "proxy_secret_missing"
    assert spa.status_code == 403


async def test_hooks_and_the_health_check_need_no_secret() -> None:
    async with _client() as client:
        hook = await client.post("/hooks/webhook/some-token", json={})
        health = await client.get("/api/v1/health")

    assert (hook.status_code, health.status_code) == (200, 200)


def test_an_empty_secret_is_refused_at_startup() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        ProxySecretMiddleware(_ok_app, secret="")
