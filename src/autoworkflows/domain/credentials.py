"""Credential kinds and the shape of each kind's secret (spec "Secrets"; stories 52, 83).

A credential's plaintext is a JSON object. Its keys depend on the kind:

- bearer:          {token}
- header:          {header_name, value}
- basic:           {username, password}
- query:           {param, value}
- discord_webhook: {url}
- smtp:            {host, port, username, password, security}; `security` is none, starttls or
                   ssl. `username` and `password` may be empty (a local mail catcher needs none).
- google_service_account: {key_json, scopes}; `key_json` is the service account's JSON key file
                   (multi-line), `scopes` the space-separated OAuth scopes (domain/google_jwt.py).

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

from autoworkflows.domain.google_jwt import (
    ServiceAccountKey,
    ServiceAccountKeyError,
    parse_service_account_key,
)

CredentialKind = Literal[
    "bearer", "header", "basic", "query", "discord_webhook", "smtp", "google_service_account"
]
CREDENTIAL_KINDS: tuple[str, ...] = (
    "bearer",
    "header",
    "basic",
    "query",
    "discord_webhook",
    "smtp",
    "google_service_account",
)
GOOGLE_SERVICE_ACCOUNT_KIND = "google_service_account"
GOOGLE_DEFAULT_SCOPES = "https://www.googleapis.com/auth/spreadsheets"

MIN_SECRET_VALUE_LENGTH = 4
MAX_SECRET_VALUE_LENGTH = 4096

# RFC 9110 token characters: header and query parameter names.
_TOKEN = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
# A multi-line secret field may hold line breaks and tabs (a JSON file has them), but no other
# control character. Only the fields listed in _MULTILINE_FIELDS may use it.
_CONTROL_MULTILINE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MULTILINE_FIELDS: frozenset[tuple[str, str]] = frozenset(
    {(GOOGLE_SERVICE_ACCOUNT_KIND, "key_json")}
)
# The token endpoints a service account key may name. Google's own endpoint is the only one in
# production; tests extend this tuple with the scripted server, like DISCORD_WEBHOOK_ORIGINS.
GOOGLE_TOKEN_URIS: tuple[str, ...] = ("https://oauth2.googleapis.com/token",)
# Discord webhook URLs: <origin>/api/webhooks/<id>/<token>, nothing else. The origin must be one
# of DISCORD_WEBHOOK_ORIGINS. Tests add the scripted server's origin to it (its only seam).
DISCORD_WEBHOOK_ORIGINS: tuple[str, ...] = ("https://discord.com", "https://discordapp.com")
_DISCORD_PATH = re.compile(r"/api/webhooks/(?P<id>\d+)/(?P<token>[A-Za-z0-9_-]+)")


def _discord_match(url: str) -> re.Match[str] | None:
    for origin in DISCORD_WEBHOOK_ORIGINS:
        if url.startswith(origin + "/"):
            return _DISCORD_PATH.fullmatch(url[len(origin) :])
    return None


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


class GoogleServiceAccountSecret(_Secret):
    """A service account key file (domain/google_jwt.py) and the scopes its token asks for. The
    key is one secret field: the form takes the whole JSON file, multi-line."""

    key_json: str = Field(
        min_length=MIN_SECRET_VALUE_LENGTH,
        max_length=MAX_SECRET_VALUE_LENGTH,
        json_schema_extra={
            "label": "Service account key (JSON)",
            "secret": True,
            "multiline": True,
        },
    )
    scopes: str = Field(
        default=GOOGLE_DEFAULT_SCOPES,
        min_length=1,
        max_length=2000,
        json_schema_extra={"label": "Scopes (space-separated)"},
    )


class SmtpSecret(_Secret):
    """An SMTP server (the Email Node's transport). `port` is kept as a string like every secret
    value, and is checked to be a port number. Without a username there is no login."""

    host: str = Field(min_length=1, max_length=255)
    port: str = Field(min_length=1, max_length=5)
    username: str = Field(default="", max_length=MAX_SECRET_VALUE_LENGTH)
    password: str = Field(default="", max_length=MAX_SECRET_VALUE_LENGTH)
    security: Literal["none", "starttls", "ssl"] = "starttls"


# The kind registry: each kind's secret model. CREDENTIAL_KINDS above lists the same keys.
_MODELS: dict[str, type[_Secret]] = {
    "bearer": BearerSecret,
    "header": HeaderSecret,
    "basic": BasicSecret,
    "query": QuerySecret,
    "discord_webhook": DiscordWebhookSecret,
    "smtp": SmtpSecret,
    GOOGLE_SERVICE_ACCOUNT_KIND: GoogleServiceAccountSecret,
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
        pattern = _CONTROL_MULTILINE if (kind, name) in _MULTILINE_FIELDS else _CONTROL
        if pattern.search(value):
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
    if kind == "smtp":
        port = values["port"]
        if not port.isascii() or not port.isdigit() or not 1 <= int(port) <= 65535:
            raise SecretError("/secret/port", "secret_invalid", "/secret/port is not a port number")
        if any(ch.isspace() for ch in values["host"]):
            raise SecretError("/secret/host", "secret_invalid", "/secret/host is invalid")
    if kind == "discord_webhook" and _discord_match(values["url"]) is None:
        raise SecretError(
            "/secret/url", "secret_invalid", "/secret/url is not a Discord webhook URL"
        )
    if kind == GOOGLE_SERVICE_ACCOUNT_KIND:
        key = _service_account_key(values["key_json"])
        if key.token_uri not in GOOGLE_TOKEN_URIS:
            raise SecretError(
                "/secret/key_json",
                "secret_invalid",
                "/secret/key_json: token_uri is not Google's token endpoint",
            )


def _service_account_key(key_json: str) -> ServiceAccountKey:
    try:
        return parse_service_account_key(key_json)
    except ServiceAccountKeyError as exc:
        raise SecretError(
            "/secret/key_json", "secret_invalid", f"/secret/key_json: {exc.message}"
        ) from None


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
        match = _discord_match(secret["url"])
        token = match.group("token") if match is not None else ""
        return [secret["url"], token] if len(token) >= MIN_SECRET_VALUE_LENGTH else [secret["url"]]
    if kind == GOOGLE_SERVICE_ACCOUNT_KIND:
        # The whole key file and its private key: both would reveal the service account.
        key = _service_account_key(secret["key_json"])
        return [secret["key_json"], key.private_key]
    if kind == "smtp":
        # Only the password is secret. Too short a value cannot be redacted reliably (see the
        # module docstring), so it is left out.
        password = secret["password"]
        return [password] if len(password) >= MIN_SECRET_VALUE_LENGTH else []
    raise SecretError("/kind", "unknown_kind", f"unknown credential kind {kind!r}")
