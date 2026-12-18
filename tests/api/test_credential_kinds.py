"""The Credential kinds endpoint: every kind with its fields, read from the domain registry."""

import json
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import AsyncClient
from pydantic import BaseModel, ConfigDict, Field

from autoworkflows.domain import credentials as credential_domain

API = "/api/v1"


async def _kinds(client: AsyncClient) -> dict[str, dict[str, Any]]:
    response = await client.get(f"{API}/credential-kinds")
    assert response.status_code == 200, response.text
    return {item["kind"]: item for item in response.json()}


def _fields(kind: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {field["name"]: field for field in kind["fields"]}


async def test_every_registered_kind_is_listed_with_its_fields(app_client: AsyncClient) -> None:
    kinds = await _kinds(app_client)

    assert set(kinds) >= {"bearer", "header", "basic", "query", "discord_webhook"}
    bearer = _fields(kinds["bearer"])
    assert bearer["token"] == {
        "name": "token",
        "label": "Token",
        "secret": True,
        "required": True,
        "type": "string",
        "choices": [],
        "multiline": False,
    }
    header = _fields(kinds["header"])
    assert header["header_name"]["secret"] is False
    assert header["value"]["secret"] is True
    assert [f["name"] for f in kinds["basic"]["fields"]] == ["username", "password"]
    assert _fields(kinds["basic"])["username"]["secret"] is False
    assert kinds["discord_webhook"]["label"] == "Discord webhook"


def _sample_value(field: dict) -> object:
    """A value the field's declared type and choices accept."""
    if field["name"] == "port":
        return "587"
    if field["choices"]:
        return field["choices"][0]
    return "a-valid-value-1234"


async def test_the_listed_fields_are_the_ones_the_credential_api_accepts(
    app_client: AsyncClient,
) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode("ascii")
    for kind, spec in (await _kinds(app_client)).items():
        secret = {f["name"]: _sample_value(f) for f in spec["fields"] if f["required"]}
        if kind == "discord_webhook":
            secret = {"url": "https://discord.com/api/webhooks/123/abc-DEF_ghi"}
        if kind == "slack_webhook":
            secret = {"url": "https://hooks.slack.com/services/T0123ABC/B0456DEF/abcDEF123xyz"}
        if kind == "telegram_bot":
            secret = {"token": "123456789:AAFakeTokenForTestsOnly_0123456789"}
        if kind == "openai_compatible":
            secret = {"base_url": "https://llm.example.test/v1"}
        if kind == "resend":
            # `from` must be one email address (ticket 05), so the generic sample does not fit.
            secret = {"api_key": "re_sample_key_1234", "from": "noreply@example.test"}
        if kind == "google_service_account":
            key_json = {
                "type": "service_account",
                "private_key": pem,
                "client_email": "bot@demo.iam.gserviceaccount.com",
                "token_uri": "https://oauth2.googleapis.com/token",
            }
            secret = {"key_json": json.dumps(key_json, indent=2)}
        response = await app_client.post(
            f"{API}/credentials", json={"name": f"cred-{kind}", "kind": kind, "secret": secret}
        )

        assert response.status_code == 201, (kind, response.text)


async def test_a_kind_added_to_the_domain_registry_appears_without_an_api_change(
    app_client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    class TeaSecret(BaseModel):
        model_config = ConfigDict(extra="forbid")

        host: str
        port: int = 25
        password: str
        security: str = Field(default="starttls", json_schema_extra={"label": "Security mode"})
        api_note: str = Field(default="", json_schema_extra={"label": "Note", "secret": True})

    registry = dict(credential_domain._MODELS)  # pyright: ignore[reportPrivateUsage]
    registry["tea"] = TeaSecret  # type: ignore[assignment]
    monkeypatch.setattr(credential_domain, "_MODELS", registry)

    tea = (await _kinds(app_client))["tea"]

    fields = _fields(tea)
    assert tea["label"] == "Tea"
    assert [f["name"] for f in tea["fields"]] == [
        "host",
        "port",
        "password",
        "security",
        "api_note",
    ]
    assert fields["host"]["required"] is True
    assert fields["host"]["secret"] is False
    assert fields["port"]["type"] == "integer"
    assert fields["port"]["required"] is False
    assert fields["password"]["secret"] is True
    assert fields["security"]["label"] == "Security mode"
    assert fields["api_note"]["secret"] is True
