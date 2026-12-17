"""Recipient lists for the Email Node (spec "Email"). Pure.

The `to` field of an Email Node is one address or several, separated by commas or semicolons. An
address is `local@domain`: no whitespace (so no header injection through a Template), no angle
brackets or quotes. Anyone may be a recipient; the only check is that the text is an address.
"""

import re

_ADDRESS = re.compile(r"[^\s@,;<>\"']+@[^\s@,;<>\"']+")
_SEPARATORS = re.compile(r"[,;]")

MAX_RECIPIENTS = 100


class RecipientError(ValueError):
    """The recipient text is empty or holds something that is not an address. The message names
    the position, never the text."""


def parse_recipients(text: str) -> tuple[str, ...]:
    """The addresses in `text`, in order, without duplicates. Raises RecipientError."""
    found: list[str] = []
    for part in _SEPARATORS.split(text):
        address = part.strip()
        if not address:
            continue
        if _ADDRESS.fullmatch(address) is None:
            raise RecipientError(f"recipient {len(found) + 1} is not an email address")
        if address not in found:
            found.append(address)
    if not found:
        raise RecipientError("there is no recipient")
    if len(found) > MAX_RECIPIENTS:
        raise RecipientError(f"there are more than {MAX_RECIPIENTS} recipients")
    return tuple(found)
