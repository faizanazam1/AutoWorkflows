"""Credential kinds and the shape of each kind's secret (spec "Secrets"; stories 52, 83).

A credential's plaintext is a JSON object. Its keys depend on the kind:

- bearer:          {token}
- header:          {header_name, value}
- basic:           {username, password}
- query:           {param, value}
- discord_webhook: {url}

Secret values are checked here, when stored, so a bad value is refused before it is encrypted.
Error messages never repeat the value they reject: a pydantic error would, so the parsing below
reports only the field path and a short code.

Every secret value must be at least MIN_SECRET_VALUE_LENGTH characters. The redactor (engine)
scrubs only values it knows about, so a shorter secret could not be protected.
"""

import re
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

CredentialKind = Literal["bearer", "header", "basic", "query", "discord_webhook"]
CREDENTIAL_KINDS: tuple[str, ...] = ("bearer", "header", "basic", "query", "discord_webhook")

MIN_SECRET_VALUE_LENGTH = 4
MAX_SECRET_VALUE_LENGTH = 4096

# RFC 9110 token characters: header and query parameter names.
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# Discord webhook URLs: https://discord.com/api/webhooks/<id>/<token>, nothing else.
_DISCORD_URL = re.compile(
    r"https://(?:discord\.com|discordapp\.com)/api/webhooks/(?P<id>\d+)/(?P<token>[A-Za-z0-9_-]+)"
)


class SecretError(ValueError):
    """The secret does not have the shape its kind needs. `path` names the field; the message
    carries no secret value."""

    def __init__(self, path: str, code: str, message: str) -> None:
        super().__init__(message)
        self.path = path
        self.code = code
        self.message = message


class _Secret(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _value_field() -> Any:
    return Field(min_length=MIN_SECRET_VALUE_LENGTH, max_length=MAX_SECRET_VALUE_LENGTH)


class BearerSecret(_Secret):
    token: str = _value_field()


class HeaderSecret(_Secret):
    header_name: str = Field(min_length=1, max_length=100)
    value: str = _value_field()


class BasicSecret(_Secret):
    username: str = Field(min_length=1, max_length=MAX_SECRET_VALUE_LENGTH)
    password: str = _value_field()


class QuerySecret(_Secret):
    param: str = Field(min_length=1, max_length=100)
    value: str = _value_field()


class DiscordWebhookSecret(_Secret):
    url: str = Field(min_length=1, max_length=512)


_MODELS: dict[str, type[_Secret]] = {
    "bearer": BearerSecret,
    "header": HeaderSecret,
    "basic": BasicSecret,
    "query": QuerySecret,
    "discord_webhook": DiscordWebhookSecret,
}


def parse_secret(kind: str, secret: Any) -> dict[str, str]:
    """Validate `secret` against its kind and return it as a plain dict of strings.

    Raises SecretError. Its path and code are safe to show; the value is never included.
    """
    model = _MODELS.get(kind)
    if model is None:
        raise SecretError("/kind", "unknown_kind", f"unknown credential kind {kind!r}")
    if not isinstance(secret, Mapping):
        raise SecretError("/secret", "secret_invalid", "the secret must be a JSON object")
    try:
        parsed = model.model_validate(secret)
    except ValidationError as exc:
        # Report the first failing field, without the input (pydantic repeats it in `input`).
        first = exc.errors(include_input=False)[0]
        path = "/secret/" + "/".join(str(part) for part in first.get("loc", ()))
        code = "secret_invalid" if first.get("type") != "missing" else "secret_missing_field"
        raise SecretError(path, code, f"{path} is not valid for kind {kind!r}") from None
    values = parsed.model_dump()
    for name, value in values.items():
        if _CONTROL.search(value):
            raise SecretError(
                f"/secret/{name}", "secret_invalid", f"/secret/{name} has a control character"
            )
    _check_kind_rules(kind, values)
    return {name: str(value) for name, value in values.items()}


def _check_kind_rules(kind: str, values: dict[str, Any]) -> None:
    if kind == "header" and not _TOKEN.fullmatch(values["header_name"]):
        raise SecretError("/secret/header_name", "secret_invalid", "/secret/header_name is invalid")
    if kind == "query" and not _TOKEN.fullmatch(values["param"]):
        raise SecretError("/secret/param", "secret_invalid", "/secret/param is invalid")
    if kind == "basic" and ":" in values["username"]:
        raise SecretError(
            "/secret/username", "secret_invalid", "/secret/username cannot contain a colon"
        )
    if kind == "discord_webhook" and not _DISCORD_URL.fullmatch(values["url"]):
        raise SecretError(
            "/secret/url", "secret_invalid", "/secret/url is not a Discord webhook URL"
        )


def secret_values(kind: str, secret: Mapping[str, str]) -> list[str]:
    """Every string that must never appear in output: the secret values, and for basic auth the
    joined `username:password` that Basic auth sends. The engine's redactor derives the base64
    and URL-encoded forms of each of them."""
    if kind == "bearer":
        return [secret["token"]]
    if kind == "header":
        return [secret["value"]]
    if kind == "basic":
        return [
            secret["username"],
            secret["password"],
            f"{secret['username']}:{secret['password']}",
        ]
    if kind == "query":
        return [secret["value"]]
    if kind == "discord_webhook":
        match = _DISCORD_URL.fullmatch(secret["url"])
        token = match.group("token") if match is not None else ""
        return [secret["url"], token] if len(token) >= MIN_SECRET_VALUE_LENGTH else [secret["url"]]
    raise SecretError("/kind", "unknown_kind", f"unknown credential kind {kind!r}")
