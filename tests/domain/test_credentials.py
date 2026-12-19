"""Secret shapes per credential kind (domain/credentials.py): accepted, refused, never echoed."""

import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from autoworkflows.domain.credentials import (
    CREDENTIAL_KINDS,
    SecretError,
    display_value,
    parse_secret,
    secret_values,
)

VALUE = "s3cret-VALUE-1"


@pytest.mark.parametrize(
    ("kind", "secret"),
    [
        ("bearer", {"token": VALUE}),
        ("header", {"header_name": "X-Api-Key", "value": VALUE}),
        ("basic", {"username": "alice", "password": VALUE}),
        ("query", {"param": "api_key", "value": VALUE}),
        (
            "discord_webhook",
            {"url": "https://discordapp.com/api/webhooks/1234/abc_DEF-1"},
        ),
        (
            "slack_webhook",
            {"url": "https://hooks.slack.com/services/T0123ABC/B0456DEF/abcDEF123xyz"},
        ),
        (
            "smtp",
            {
                "host": "smtp.example.org",
                "port": "587",
                "username": "mailer",
                "password": VALUE,
                "security": "starttls",
            },
        ),
        (
            "telegram_bot",
            {"token": "123456789:AAFakeTokenForTestsOnly_0123456789"},
        ),
        (
            "imap",
            {
                "host": "imap.gmail.com",
                "port": "993",
                "username": "me@gmail.com",
                "password": VALUE,
                "security": "ssl",
            },
        ),
    ],
)
def test_a_valid_secret_is_accepted(kind: str, secret: dict[str, str]) -> None:
    assert parse_secret(kind, secret) == secret


def test_an_smtp_secret_needs_only_a_host_and_a_port_and_defaults_the_rest() -> None:
    assert parse_secret("smtp", {"host": "mailcatcher", "port": "1025"}) == {
        "host": "mailcatcher",
        "port": "1025",
        "username": "",
        "password": "",
        "security": "starttls",
    }


@pytest.mark.parametrize(
    ("kind", "secret", "path"),
    [
        ("bearer", {"token": "abc"}, "/secret/token"),  # shorter than four characters
        ("bearer", {"token": VALUE, "extra": "x"}, "/secret/extra"),
        ("bearer", {}, "/secret/token"),
        ("header", {"header_name": "bad name", "value": VALUE}, "/secret/header_name"),
        ("header", {"header_name": "X-A", "value": "line\r\nbreak"}, "/secret/value"),
        ("basic", {"username": "al:ice", "password": VALUE}, "/secret/username"),
        ("query", {"param": "a b", "value": VALUE}, "/secret/param"),
        ("discord_webhook", {"url": "https://evil.example/api/webhooks/1/abc"}, "/secret/url"),
        ("discord_webhook", {"url": "http://discord.com/api/webhooks/1/abc"}, "/secret/url"),
        ("slack_webhook", {"url": "https://evil.example/services/T1/B2/abcdef"}, "/secret/url"),
        ("slack_webhook", {"url": "http://hooks.slack.com/services/T1/B2/abcdef"}, "/secret/url"),
        ("slack_webhook", {"url": "https://hooks.slack.com/services/T1/B2"}, "/secret/url"),
        ("slack_webhook", {"url": "https://hooks.slack.com/services/T1/B2/abc-def"}, "/secret/url"),
        (
            "slack_webhook",
            {"url": "https://hooks.slack.com/services/T1/B2/abcdef?x=1"},
            "/secret/url",
        ),
        ("smtp", {"port": "25"}, "/secret/host"),
        ("smtp", {"host": "mail", "port": "0"}, "/secret/port"),
        ("smtp", {"host": "mail", "port": "70000"}, "/secret/port"),
        ("smtp", {"host": "mail", "port": "smtp"}, "/secret/port"),
        ("smtp", {"host": "ma il", "port": "25"}, "/secret/host"),
        ("smtp", {"host": "mail", "port": "25", "security": "tls13"}, "/secret/security"),
        ("imap", {"host": "imap.example", "port": "993"}, "/secret/username"),
        (
            "imap",
            {"host": "imap.example", "port": "993", "username": "a", "password": "p"},
            "/secret/password",
        ),
        (
            "imap",
            {"host": "imap example", "port": "993", "username": "a", "password": VALUE},
            "/secret/host",
        ),
        (
            "imap",
            {"host": "imap.example", "port": "0", "username": "a", "password": VALUE},
            "/secret/port",
        ),
        (
            "imap",
            {
                "host": "imap.example",
                "port": "993",
                "username": "a",
                "password": VALUE,
                "security": "tls13",
            },
            "/secret/security",
        ),
        ("nope", {"token": VALUE}, "/kind"),
    ],
)
def test_an_invalid_secret_is_refused_with_its_path_and_no_value(
    kind: str, secret: dict[str, str], path: str
) -> None:
    with pytest.raises(SecretError) as info:
        parse_secret(kind, secret)
    assert info.value.path == path
    assert VALUE not in str(info.value)
    assert "evil.example" not in str(info.value)


def test_secret_values_for_basic_include_the_joined_pair() -> None:
    values = secret_values("basic", {"username": "alice", "password": VALUE})
    assert f"alice:{VALUE}" in values


def test_only_the_smtp_password_is_a_secret_value() -> None:
    secret = parse_secret(
        "smtp", {"host": "mail", "port": "25", "username": "mailer", "password": VALUE}
    )
    assert secret_values("smtp", secret) == [VALUE]
    open_relay = parse_secret("smtp", {"host": "mail", "port": "25"})
    assert secret_values("smtp", open_relay) == []


@pytest.mark.parametrize(
    "token",
    [
        "123456789:short",
        "123456789AAFakeTokenForTestsOnly_0123456789",
        ":AAFakeTokenForTestsOnly_0123456789",
        "123456789:has space in the secret part_0123456789",
    ],
)
def test_a_telegram_token_must_have_the_bot_id_and_a_secret_part(token: str) -> None:
    with pytest.raises(SecretError) as refused:
        parse_secret("telegram_bot", {"token": token})

    assert refused.value.path == "/secret/token"
    assert token not in str(refused.value)


def test_secret_values_for_telegram_is_the_token() -> None:
    token = "123456789:AAFakeTokenForTestsOnly_0123456789"
    assert secret_values("telegram_bot", {"token": token}) == [token]


def test_an_imap_secret_defaults_to_ssl_and_only_its_password_is_secret() -> None:
    secret = parse_secret(
        "imap", {"host": "imap.gmail.com", "port": "993", "username": "me", "password": VALUE}
    )
    assert secret["security"] == "ssl"
    assert secret_values("imap", secret) == [VALUE]


@pytest.fixture(scope="module")
def service_account_key_json() -> str:
    private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode("ascii")
    return json.dumps(
        {
            "type": "service_account",
            "private_key": pem,
            "client_email": "bot@demo.iam.gserviceaccount.com",
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    )


def _examples(service_account_key_json: str) -> dict[str, dict[str, str]]:
    """One valid secret per kind, with a non-empty secret value wherever the kind has one."""
    return {
        "bearer": {"token": VALUE},
        "header": {"header_name": "X-Api-Key", "value": VALUE},
        "basic": {"username": "alice", "password": VALUE},
        "query": {"param": "api_key", "value": VALUE},
        "discord_webhook": {"url": "https://discordapp.com/api/webhooks/1234/abc_DEF-1"},
        "slack_webhook": {"url": "https://hooks.slack.com/services/T0123ABC/B0456DEF/abcDEF123xyz"},
        "smtp": {
            "host": "smtp.example.org",
            "port": "587",
            "username": "mailer",
            "password": VALUE,
            "security": "starttls",
        },
        "telegram_bot": {"token": "123456789:AAFakeTokenForTestsOnly_0123456789"},
        "imap": {
            "host": "imap.gmail.com",
            "port": "993",
            "username": "me@gmail.com",
            "password": VALUE,
            "security": "ssl",
        },
        "anthropic": {"api_key": VALUE},
        "openai": {"api_key": VALUE},
        "gemini": {"api_key": VALUE},
        "openai_compatible": {"base_url": "http://localhost:11434/v1", "api_key": VALUE},
        "resend": {"api_key": VALUE, "from": "team@example.org"},
        "google_service_account": {
            "key_json": service_account_key_json,
            "scopes": "https://www.googleapis.com/auth/spreadsheets",
        },
    }


def test_every_kind_has_an_example_for_the_display_value_tests() -> None:
    # Keeps the cases below exhaustive when a kind is added.
    assert set(CREDENTIAL_KINDS) == set(_examples("{}"))


@pytest.mark.parametrize(
    ("kind", "secret", "expected"),
    [
        (
            "google_service_account",
            {"key_json": "placeholder"},
            "bot@demo.iam.gserviceaccount.com",
        ),
        (
            "smtp",
            {"host": "smtp.example.org", "port": "587", "username": "mailer"},
            "mailer@smtp.example.org:587",
        ),
        ("smtp", {"host": "mailcatcher", "port": "1025", "username": ""}, "mailcatcher:1025"),
        (
            "imap",
            {"host": "imap.gmail.com", "port": "993", "username": "me@gmail.com"},
            "me@gmail.com@imap.gmail.com:993",
        ),
        (
            "openai_compatible",
            {"base_url": "http://localhost:11434/v1", "api_key": ""},
            "http://localhost:11434/v1",
        ),
        ("resend", {"api_key": VALUE, "from": "team@example.org"}, "team@example.org"),
    ],
)
def test_display_value_is_the_non_secret_detail_of_each_kind(
    kind: str, secret: dict[str, str], expected: str, service_account_key_json: str
) -> None:
    if kind == "google_service_account":
        secret = {"key_json": service_account_key_json}
    assert display_value(kind, secret) == expected


@pytest.mark.parametrize(
    ("kind", "secret"),
    [
        ("bearer", {"token": VALUE}),
        ("header", {"header_name": "X-Api-Key", "value": VALUE}),
        ("basic", {"username": "alice", "password": VALUE}),
        ("query", {"param": "api_key", "value": VALUE}),
        ("discord_webhook", {"url": "https://discordapp.com/api/webhooks/1234/abc_DEF-1"}),
        (
            "slack_webhook",
            {"url": "https://hooks.slack.com/services/T0123ABC/B0456DEF/abcDEF123xyz"},
        ),
        ("telegram_bot", {"token": "123456789:AAFakeTokenForTestsOnly_0123456789"}),
        ("anthropic", {"api_key": VALUE}),
        ("openai", {"api_key": VALUE}),
        ("gemini", {"api_key": VALUE}),
    ],
)
def test_secret_kinds_have_no_display_value(kind: str, secret: dict[str, str]) -> None:
    assert display_value(kind, secret) is None


def test_no_display_value_contains_a_secret_value_for_any_kind(
    service_account_key_json: str,
) -> None:
    for kind, raw in _examples(service_account_key_json).items():
        secret = parse_secret(kind, raw)
        shown = display_value(kind, secret)
        if shown is None:
            continue
        for value in secret_values(kind, secret):
            assert value not in shown, kind


@pytest.mark.parametrize("scopes", ["", "   "])
def test_blank_google_scopes_mean_the_default_scope(
    scopes: str, service_account_key_json: str
) -> None:
    # An API client that sends the optional field empty gets the same as leaving it out.
    secret = parse_secret(
        "google_service_account", {"key_json": service_account_key_json, "scopes": scopes}
    )

    assert secret["scopes"] == "https://www.googleapis.com/auth/spreadsheets"
