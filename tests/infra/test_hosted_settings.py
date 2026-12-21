"""Settings for the hosted preview (ADR-0016): a provider's database URL, the proxy secret, TLS."""

import pytest
from pydantic import ValidationError
from sqlalchemy.engine import make_url

from autoworkflows.infra.db import listener_connect_kwargs
from autoworkflows.infra.settings import DEV_SECRET_KEYS, Settings, normalize_database_url

NEON_URL = (
    "postgresql://neondb_owner:pw@ep-cool-1.eu-central-1.aws.neon.tech/neondb"
    "?sslmode=require&channel_binding=require"
)
OTHER_KEYRING = "v1:b3RoZXIta2V5LW5vdC10aGUtZGV2LWtleS0xMjM0NTY="


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": "postgresql+asyncpg://u:p@localhost/db",
        "secret_keys": DEV_SECRET_KEYS,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def test_a_neon_url_becomes_the_asyncpg_form_with_tls() -> None:
    url = make_url(normalize_database_url(NEON_URL))

    assert url.drivername == "postgresql+asyncpg"
    assert dict(url.query) == {"ssl": "require"}
    assert (url.host, url.database, url.password) == (
        "ep-cool-1.eu-central-1.aws.neon.tech",
        "neondb",
        "pw",
    )


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+asyncpg://aw:aw@localhost:5432/autoworkflows",
        "postgresql+asyncpg://u:p@h/db?ssl=require",
    ],
)
def test_an_asyncpg_url_without_libpq_parameters_is_unchanged(url: str) -> None:
    assert normalize_database_url(url) == url


def test_the_role_urls_keep_the_tls_parameter() -> None:
    settings = _settings(database_url=NEON_URL)

    for role_url in (settings.api_database_url, settings.engine_database_url):
        assert make_url(role_url).query == {"ssl": "require"}


def test_listener_connections_use_tls_when_the_url_asks_for_it() -> None:
    hosted = listener_connect_kwargs(make_url(normalize_database_url(NEON_URL)))
    local = listener_connect_kwargs(make_url("postgresql+asyncpg://aw:aw@localhost:5432/aw"))

    assert hosted["ssl"] == "require"
    assert "ssl" not in local


def test_the_development_keyring_is_refused_when_hosted() -> None:
    with pytest.raises(ValidationError, match="public development key"):
        _settings(aw_proxy_secret="from-render")


def test_a_hosted_instance_with_its_own_keyring_starts() -> None:
    settings = _settings(aw_proxy_secret="from-render", secret_keys=OTHER_KEYRING)

    assert settings.aw_proxy_secret is not None


def test_locally_there_is_no_proxy_secret() -> None:
    assert _settings().aw_proxy_secret is None
