from httpx import ASGITransport, AsyncClient

from autoworkflows.api.app import create_app
from autoworkflows.infra.db import build_engine
from autoworkflows.infra.settings import Settings


async def test_health_reports_database_ok(settings: Settings, engine) -> None:
    app = create_app(settings, engine)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "app": "ok", "database": "ok"}


async def test_health_returns_503_when_database_unreachable(settings: Settings) -> None:
    # Port 1 on loopback refuses connections immediately.
    bad_engine = build_engine("postgresql+asyncpg://aw:aw@127.0.0.1:1/nope")
    try:
        app = create_app(settings, bad_engine)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            response = await client.get("/api/v1/health")
    finally:
        await bad_engine.dispose()
    assert response.status_code == 503
    assert response.json()["database"] == "error"
    assert response.json()["app"] == "ok"
