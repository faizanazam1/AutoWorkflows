"""Secret shapes per credential kind (domain/credentials.py): accepted, refused, never echoed."""

import pytest

from autoworkflows.domain.credentials import SecretError, parse_secret, secret_values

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


def test_an_imap_secret_defaults_to_ssl_and_only_its_password_is_secret() -> None:
    secret = parse_secret(
        "imap", {"host": "imap.gmail.com", "port": "993", "username": "me", "password": VALUE}
    )
    assert secret["security"] == "ssl"
    assert secret_values("imap", secret) == [VALUE]
