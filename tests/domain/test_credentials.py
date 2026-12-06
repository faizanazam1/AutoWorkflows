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
    ],
)
def test_a_valid_secret_is_accepted(kind: str, secret: dict[str, str]) -> None:
    assert parse_secret(kind, secret) == secret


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
