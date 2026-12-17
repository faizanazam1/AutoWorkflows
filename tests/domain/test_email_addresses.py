"""Recipient lists of the Email Node: anyone, but only real addresses."""

import pytest

from autoworkflows.domain.email_addresses import MAX_RECIPIENTS, RecipientError, parse_recipients


def test_one_address_is_one_recipient() -> None:
    assert parse_recipients("ada@example.org") == ("ada@example.org",)


def test_commas_and_semicolons_separate_and_duplicates_collapse() -> None:
    assert parse_recipients(" a@one.example , b@two.example;a@one.example ;") == (
        "a@one.example",
        "b@two.example",
    )


@pytest.mark.parametrize(
    "text",
    ["", "  ", ",;", "not-an-address", "a@b@c", "Ada <ada@example.org>", "a b@example.org"]
    + ["ada@example.org\r\nBcc: x@example.org", '"ada"@example.org'],
)
def test_text_that_is_not_an_address_is_refused_without_echoing_it(text: str) -> None:
    with pytest.raises(RecipientError) as info:
        parse_recipients(text)
    assert "example.org" not in str(info.value)


def test_a_local_name_without_a_dot_is_an_address() -> None:
    assert parse_recipients("me@localhost") == ("me@localhost",)


def test_too_many_recipients_are_refused() -> None:
    many = ",".join(f"u{n}@example.org" for n in range(MAX_RECIPIENTS + 1))
    with pytest.raises(RecipientError):
        parse_recipients(many)
