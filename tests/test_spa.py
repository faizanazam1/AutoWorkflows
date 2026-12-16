from pathlib import Path

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from autoworkflows.api.app import create_app
from autoworkflows.infra.settings import Settings
from tests.harness.database import TestDatabase


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    root = tmp_path / "dist"
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text("<html><body>SPA-INDEX</body></html>")
    (root / "assets" / "app.js").write_text("console.log('asset');")
    return root


@pytest_asyncio.fixture(loop_scope="function")
async def client(settings: Settings, db: TestDatabase, dist: Path):
    app = create_app(settings.model_copy(update={"spa_dist_dir": dist}), db.api_engine)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as c:
        yield c


async def test_root_serves_index(client: AsyncClient) -> None:
    response = await client.get("/")
    assert response.status_code == 200
    assert "SPA-INDEX" in response.text


async def test_static_asset_served_as_is(client: AsyncClient) -> None:
    response = await client.get("/assets/app.js")
    assert response.status_code == 200
    assert "console.log('asset')" in response.text


async def test_client_route_falls_back_to_index(client: AsyncClient) -> None:
    response = await client.get("/some/client/route")
    assert response.status_code == 200
    assert "SPA-INDEX" in response.text


async def test_unknown_api_path_is_json_404(client: AsyncClient) -> None:
    response = await client.get("/api/v1/nope")
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    body = response.json()
    assert body["status"] == 404
    assert body["code"] == "not_found"


async def test_hooks_path_is_not_swallowed_by_spa(client: AsyncClient) -> None:
    response = await client.get("/hooks/some-webhook")
    assert response.status_code == 404


async def test_placeholder_when_dist_missing(settings: Settings, db: TestDatabase) -> None:
    app = create_app(settings, db.api_engine)  # settings point at a non-existent dist dir
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://localhost") as c:
        response = await c.get("/")
        fallback = await c.get("/client/route")
    assert response.status_code == 200
    assert "AutoWorkflows" in response.text
    assert fallback.status_code == 200
    assert "AutoWorkflows" in fallback.text
