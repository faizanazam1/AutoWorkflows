"""The system endpoint for the About box."""

from httpx import AsyncClient

API = "/api/v1"


async def test_system_reports_the_version_role_and_health(app_client: AsyncClient) -> None:
    response = await app_client.get(f"{API}/system")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["version"]
    assert body["role"] == "all"
    assert body["health"] == {"status": "ok", "app": "ok", "database": "ok"}
