"""Cloudflare Access tokens on the hosted preview (ADR-0017): checking them, and the settings.

The verifier and the middleware are exercised on their own, with locally generated RSA keys and a
stubbed certs endpoint (tests/harness/access.py), so these tests need no database.
"""

import time

import jwt
import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from starlette.types import Receive, Scope, Send

from autoworkflows.api.access import (
    MIN_REFRESH_S,
    AccessIdentityMiddleware,
    AccessKeysUnavailable,
    AccessTokenInvalid,
    AccessVerifier,
)
from autoworkflows.infra.settings import Settings
from tests.harness.access import AUDIENCE, ISSUER, TEAM_DOMAIN, TOKEN_HEADER, AccessKeys, FakeClock

DB_URL = "postgresql+asyncpg://u:p@localhost:5432/db"
HOSTED_KEYS = "v1:" + "A" * 43 + "="


# ---- the token ------------------------------------------------------------------------------


async def test_a_valid_token_gives_its_email_in_lower_case() -> None:
    keys = AccessKeys()

    email = await keys.verifier().verify(keys.token("Ada.Lovelace@Example.COM"))

    assert email == "ada.lovelace@example.com"


@pytest.mark.parametrize(
    "claims",
    [
        {"aud": ["someone-elses-application"]},
        {"aud": None},
        {"iss": "https://other-team.cloudflareaccess.com"},
        {"iss": None},
        {"exp": int(time.time()) - 3600},
        {"exp": None},
        {"email": None},
        {"email": "  "},
    ],
    ids=[
        "wrong-audience",
        "no-audience",
        "wrong-issuer",
        "no-issuer",
        "expired",
        "no-expiry",
        "no-email",
        "blank-email",
    ],
)
async def test_a_token_with_a_wrong_or_missing_claim_is_refused(claims: dict[str, object]) -> None:
    keys = AccessKeys()
    email = claims.pop("email", "ada@example.com")

    with pytest.raises(AccessTokenInvalid):
        await keys.verifier().verify(keys.token(email, **claims))  # type: ignore[arg-type]


async def test_a_token_signed_by_an_unknown_key_is_refused_after_refetching_the_keys() -> None:
    keys = AccessKeys()
    clock = FakeClock()
    verifier = keys.verifier(clock)
    await verifier.verify(keys.token())
    clock.now += MIN_REFRESH_S

    with pytest.raises(AccessTokenInvalid, match="unknown key"):
        await verifier.verify(keys.token(kid=keys.unpublished_key()))
    assert keys.fetches == 2


async def test_a_rotated_key_is_fetched_when_its_id_first_appears() -> None:
    keys = AccessKeys()
    clock = FakeClock()
    verifier = keys.verifier(clock)
    await verifier.verify(keys.token())
    keys.rotate()
    clock.now += MIN_REFRESH_S

    assert await verifier.verify(keys.token("grace@example.com")) == "grace@example.com"
    assert keys.fetches == 2


async def test_the_keys_are_cached_and_unknown_ids_refetch_at_most_once_per_interval() -> None:
    keys = AccessKeys()
    clock = FakeClock()
    verifier = keys.verifier(clock)
    for _ in range(3):
        await verifier.verify(keys.token())
    for _ in range(3):
        with pytest.raises(AccessTokenInvalid):
            await verifier.verify(keys.token(kid=keys.unpublished_key()))

    assert keys.fetches == 1


async def test_a_token_signed_by_another_key_under_a_published_id_is_refused() -> None:
    keys = AccessKeys()
    forged = keys.token(kid=keys.unpublished_key(), header_kid=keys.kid)

    with pytest.raises(AccessTokenInvalid, match="Signature"):
        await keys.verifier().verify(forged)


@pytest.mark.parametrize("token", ["", "not-a-jwt", "a.b.c"])
async def test_a_malformed_token_is_refused(token: str) -> None:
    with pytest.raises(AccessTokenInvalid):
        await AccessKeys().verifier().verify(token)


async def test_an_hs256_token_is_refused() -> None:
    keys = AccessKeys()
    token = jwt.encode(
        {"aud": AUDIENCE, "iss": ISSUER, "exp": int(time.time()) + 60, "email": "a@b.c"},
        "a-shared-secret-of-at-least-thirty-two-bytes",
        algorithm="HS256",
        headers={"kid": keys.kid},
    )

    with pytest.raises(AccessTokenInvalid):
        await keys.verifier().verify(token)


async def test_keys_that_cannot_be_fetched_are_reported_as_unavailable() -> None:
    keys = AccessKeys()
    keys.failing = True

    with pytest.raises(AccessKeysUnavailable):
        await keys.verifier().verify(keys.token())


def test_the_team_domain_is_accepted_with_or_without_a_scheme() -> None:
    for value in (TEAM_DOMAIN, f"https://{TEAM_DOMAIN}/"):
        verifier = AccessVerifier(value, AUDIENCE)
        assert verifier.issuer == ISSUER
        assert verifier.certs_url == f"{ISSUER}/cdn-cgi/access/certs"


# ---- the middleware -------------------------------------------------------------------------


async def _echo_email(scope: Scope, receive: Receive, send: Send) -> None:
    body = scope.get("state", {}).get("access_email", "").encode()
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": body})


def _client(keys: AccessKeys) -> AsyncClient:
    app = AccessIdentityMiddleware(_echo_email, verifier=keys.verifier())
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://aw.onrender.com")


async def test_the_middleware_passes_the_email_of_a_valid_token_on() -> None:
    keys = AccessKeys()
    async with _client(keys) as client:
        response = await client.get(
            "/api/v1/workflows", headers={TOKEN_HEADER: keys.token("Ada@Example.com")}
        )

    assert response.status_code == 200
    assert response.text == "ada@example.com"


async def test_a_request_without_a_token_is_refused_even_with_the_email_header() -> None:
    keys = AccessKeys()
    async with _client(keys) as client:
        bare = await client.get("/api/v1/workflows")
        spoofed = await client.get(
            "/api/v1/workflows",
            headers={"Cf-Access-Authenticated-User-Email": "ada@example.com"},
        )
        spa = await client.get("/")

    for response in (bare, spoofed, spa):
        assert response.status_code == 401
        assert response.headers["content-type"].startswith("application/problem+json")
        assert response.json()["code"] == "access_token_missing"


async def test_a_request_with_a_bad_token_is_refused() -> None:
    keys = AccessKeys()
    async with _client(keys) as client:
        response = await client.get(
            "/api/v1/workflows",
            headers={TOKEN_HEADER: keys.token(exp=int(time.time()) - 3600)},
        )

    assert response.status_code == 401
    assert response.json()["code"] == "access_token_invalid"


async def test_unreachable_keys_answer_503() -> None:
    keys = AccessKeys()
    keys.failing = True
    async with _client(keys) as client:
        response = await client.get("/api/v1/workflows", headers={TOKEN_HEADER: keys.token()})

    assert response.status_code == 503
    assert response.json()["code"] == "access_keys_unavailable"


async def test_hooks_and_the_health_check_need_no_token() -> None:
    async with _client(AccessKeys()) as client:
        hook = await client.post("/hooks/some-token", json={})
        resume = await client.post("/hooks/resume/some-token", json={})
        health = await client.get("/api/v1/health")

    assert (hook.status_code, resume.status_code, health.status_code) == (200, 200, 200)


# ---- settings -------------------------------------------------------------------------------


def _settings(**values: object) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        database_url=DB_URL,
        secret_keys=HOSTED_KEYS,
        **values,  # type: ignore[arg-type]
    )


def test_access_settings_without_the_proxy_secret_refuse_to_start() -> None:
    with pytest.raises(ValidationError, match="need AW_PROXY_SECRET"):
        _settings(aw_access_team_domain=TEAM_DOMAIN, aw_access_aud=AUDIENCE)


@pytest.mark.parametrize(
    "values",
    [{"aw_access_team_domain": TEAM_DOMAIN}, {"aw_access_aud": AUDIENCE}],
)
def test_only_one_access_setting_refuses_to_start(values: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="set both"):
        _settings(aw_proxy_secret="s3cret", **values)


def test_both_access_settings_with_the_proxy_secret_turn_per_user_mode_on() -> None:
    settings = _settings(
        aw_proxy_secret="s3cret", aw_access_team_domain=TEAM_DOMAIN, aw_access_aud=AUDIENCE
    )

    assert settings.access_enabled


def test_unset_or_blank_access_settings_leave_local_mode() -> None:
    assert not _settings().access_enabled
    assert not _settings(aw_access_team_domain=" ", aw_access_aud="").access_enabled


def test_the_access_settings_are_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AW_ACCESS_TEAM_DOMAIN", TEAM_DOMAIN)
    monkeypatch.setenv("AW_ACCESS_AUD", AUDIENCE)
    monkeypatch.setenv("AW_PROXY_SECRET", "s3cret")

    settings = _settings()

    assert (settings.aw_access_team_domain, settings.aw_access_aud) == (TEAM_DOMAIN, AUDIENCE)
