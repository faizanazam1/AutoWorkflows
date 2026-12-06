"""Per-Attempt redaction of credential values (spec "Secrets"; story 85).

An Attempt registers each secret value it fetches. Every log line, error message, stored input
and output of that Attempt is then scrubbed. A registered value is replaced in its raw form and
in its derived forms: base64 (standard and URL-safe, with and without padding) and URL-encoded
(quote, quote_plus, safe "/" and not, with lowercase percent-hex too). Replacement is
longest-first, so a longer form never leaves part of itself behind.

The redactor is pure: it does no I/O and never awaits, so the flusher task and the executor task
can share it on the event loop.
"""

import base64
import re
from collections.abc import Iterable
from typing import Any, cast
from urllib.parse import quote, quote_plus

REDACTED = "[REDACTED]"
# Values shorter than this are not registered: they would redact ordinary text.
MIN_VALUE_LENGTH = 4

_PERCENT_HEX = re.compile(r"%[0-9A-F]{2}")


def derived_forms(value: str) -> set[str]:
    """The raw value and every encoding of it that the redactor must also remove."""
    raw = value.encode("utf-8")
    forms: set[str] = {value}
    for encoded in (base64.b64encode(raw), base64.urlsafe_b64encode(raw)):
        text = encoded.decode("ascii")
        forms.add(text)
        forms.add(text.rstrip("="))
    for quoted in (
        quote(value, safe=""),
        quote(value),
        quote_plus(value, safe=""),
        quote_plus(value),
    ):
        forms.add(quoted)
        forms.add(_PERCENT_HEX.sub(lambda match: match.group(0).lower(), quoted))
    return {form for form in forms if form}


class Redactor:
    """The secret values of one Attempt, and the scrubbing of text and JSON-like values."""

    def __init__(self) -> None:
        self._forms: set[str] = set()
        self._pattern: re.Pattern[str] | None = None

    @property
    def has_secrets(self) -> bool:
        return bool(self._forms)

    def register(self, values: Iterable[str]) -> None:
        """Add secret values. Values shorter than MIN_VALUE_LENGTH are ignored."""
        added = False
        for value in values:
            if len(value) < MIN_VALUE_LENGTH:
                continue
            new_forms = derived_forms(value) - self._forms
            if new_forms:
                self._forms |= new_forms
                added = True
        if added:
            # Longest first: at any position the longest matching form wins.
            ordered = sorted(self._forms, key=len, reverse=True)
            self._pattern = re.compile("|".join(re.escape(form) for form in ordered))

    def scrub_text(self, text: str) -> str:
        if self._pattern is None:
            return text
        return self._pattern.sub(REDACTED, text)

    def scrub(self, value: Any) -> Any:
        """A copy of a JSON-like value with every string and dict key scrubbed. Numbers and
        booleans are left as they are."""
        if isinstance(value, str):
            return self.scrub_text(value)
        if isinstance(value, dict):
            scrubbed: dict[Any, Any] = {}
            for key, item in cast(dict[Any, Any], value).items():
                new_key = self.scrub_text(key) if isinstance(key, str) else key
                scrubbed[new_key] = self.scrub(item)
            return scrubbed
        if isinstance(value, list):
            items = cast(list[Any], value)
            return [self.scrub(item) for item in items]
        return value
