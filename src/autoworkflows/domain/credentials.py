"""Credential kinds and the shape of each kind's secret (spec "Secrets"; stories 52, 83).

A credential's plaintext is a JSON object. Its keys depend on the kind:

- bearer:          {token}
- header:          {header_name, value}
- basic:           {username, password}
- query:           {param, value}
- discord_webhook: {url}
- slack_webhook:   {url}
- smtp:            {host, port, username, password, security}; `security` is none, starttls or
                   ssl. `username` and `password` may be empty (a local mail catcher needs none).
- telegram_bot:    {token}; the bot token from BotFather, `<digits>:<characters>`.
- imap:            {host, port, username, password, security}; the same shape as smtp, except
                   that `security` defaults to ssl and a login is always made (the polling
                   Trigger's IMAP source reads a mailbox, e.g. Gmail with an app password).
- anthropic:       {api_key}
- openai:          {api_key}
- gemini:          {api_key}
- openai_compatible: {base_url, api_key}; `api_key` may be empty (a local Ollama needs none) and
                   `base_url` is an http or https URL with no query or fragment.
- resend:          {api_key, from}; `from` is exactly one bare email address (ticket 05).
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
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from autoworkflows.domain.email_addresses import RecipientError, parse_recipients
from autoworkflows.domain.google_jwt import (
    ServiceAccountKey,
    ServiceAccountKeyError,
    parse_service_account_key,
)

CredentialKind = Literal[
    "bearer",
    "header",
    "basic",
    "query",
    "discord_webhook",
    "slack_webhook",
    "smtp",
    "telegram_bot",
    "imap",
    "anthropic",
    "openai",
    "gemini",
    "openai_compatible",
    "resend",
    "google_service_account",
]
CREDENTIAL_KINDS: tuple[str, ...] = (
    "bearer",
    "header",
    "basic",
    "query",
    "discord_webhook",
    "slack_webhook",
    "smtp",
    "telegram_bot",
    "imap",
    "anthropic",
    "openai",
    "gemini",
    "openai_compatible",
    "resend",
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
# Slack incoming webhook URLs: <origin>/services/<T…>/<B…>/<token>, nothing else. The origin must be
# one of SLACK_WEBHOOK_ORIGINS. Tests add the scripted server's origin to it (its only seam).
SLACK_WEBHOOK_ORIGINS: tuple[str, ...] = ("https://hooks.slack.com",)
_SLACK_PATH = re.compile(
    r"/services/(?P<team>[A-Za-z0-9]+)/(?P<bot>[A-Za-z0-9]+)/(?P<token>[A-Za-z0-9]+)"
)
# Telegram bot tokens: <bot id>:<secret>, as BotFather issues them. The secret is at least 30
# characters (Telegram's own tokens are 35), so a short token is refused without a network call.
_TELEGRAM_TOKEN = re.compile(r"[0-9]+:[A-Za-z0-9_-]{30,}")


def _discord_match(url: str) -> re.Match[str] | None:
    for origin in DISCORD_WEBHOOK_ORIGINS:
        if url.startswith(origin + "/"):
            return _DISCORD_PATH.fullmatch(url[len(origin) :])
    return None


def _slack_match(url: str) -> re.Match[str] | None:
    for origin in SLACK_WEBHOOK_ORIGINS:
        if url.startswith(origin + "/"):
            return _SLACK_PATH.fullmatch(url[len(origin) :])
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


class SlackWebhookSecret(_Secret):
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

    @field_validator("scopes", mode="before")
    @classmethod
    def _blank_scopes_are_the_default(cls, value: Any) -> Any:
        # The field is optional: an empty value means the same as leaving it out.
        if isinstance(value, str) and not value.strip():
            return GOOGLE_DEFAULT_SCOPES
        return value


class SmtpSecret(_Secret):
    """An SMTP server (the Email Node's transport). `port` is kept as a string like every secret
    value, and is checked to be a port number. Without a username there is no login."""

    host: str = Field(min_length=1, max_length=255)
    port: str = Field(min_length=1, max_length=5)
    username: str = Field(default="", max_length=MAX_SECRET_VALUE_LENGTH)
    password: str = Field(default="", max_length=MAX_SECRET_VALUE_LENGTH)
    security: Literal["none", "starttls", "ssl"] = "starttls"


class TelegramBotSecret(_Secret):
    token: str = _value_field()


class ImapSecret(_Secret):
    """A mailbox server for the polling Trigger's IMAP source. Unlike SMTP, a login is always
    made, so the username and password are required. `port` is a string, checked as a port."""

    host: str = Field(min_length=1, max_length=255)
    port: str = Field(min_length=1, max_length=5)
    username: str = Field(min_length=1, max_length=MAX_SECRET_VALUE_LENGTH)
    password: str = _value_field()
    security: Literal["none", "starttls", "ssl"] = "ssl"


class ApiKeySecret(_Secret):
    """The key of a hosted AI provider (the AI Node). Required, and secret."""

    api_key: str = Field(
        min_length=1,
        max_length=MAX_SECRET_VALUE_LENGTH,
        json_schema_extra={"label": "API key", "secret": True},
    )


class OpenAICompatibleSecret(_Secret):
    """A server that speaks the OpenAI Chat Completions API (Ollama, LM Studio, vLLM, ...).
    `base_url` is the API root: the Node appends `/chat/completions`. The key is optional."""

    base_url: str = Field(
        min_length=1,
        max_length=2048,
        json_schema_extra={"label": "Base URL"},
    )
    api_key: str = Field(
        default="",
        max_length=MAX_SECRET_VALUE_LENGTH,
        json_schema_extra={"label": "API key (optional)", "secret": True},
    )


class ResendSecret(_Secret):
    """A Resend API key (the Email Node's HTTP transport, ticket 05). `from` is the sender
    address every message of this Credential is sent from. Its field is `from_address` in Python
    and `from` on the wire, because `from` is a Python keyword."""

    api_key: str = Field(
        min_length=MIN_SECRET_VALUE_LENGTH,
        max_length=MAX_SECRET_VALUE_LENGTH,
        json_schema_extra={"label": "API key", "secret": True},
    )
    from_address: str = Field(
        alias="from",
        min_length=1,
        max_length=320,
        json_schema_extra={"label": "From address"},
    )


# The kind registry: each kind's secret model. CREDENTIAL_KINDS above lists the same keys.
_MODELS: dict[str, type[_Secret]] = {
    "bearer": BearerSecret,
    "header": HeaderSecret,
    "basic": BasicSecret,
    "query": QuerySecret,
    "discord_webhook": DiscordWebhookSecret,
    "slack_webhook": SlackWebhookSecret,
    "smtp": SmtpSecret,
    "telegram_bot": TelegramBotSecret,
    "imap": ImapSecret,
    "anthropic": ApiKeySecret,
    "openai": ApiKeySecret,
    "gemini": ApiKeySecret,
    "openai_compatible": OpenAICompatibleSecret,
    "resend": ResendSecret,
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
    values = parsed.model_dump(by_alias=True)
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
    if kind in ("smtp", "imap"):
        port = values["port"]
        if not port.isascii() or not port.isdigit() or not 1 <= int(port) <= 65535:
            raise SecretError("/secret/port", "secret_invalid", "/secret/port is not a port number")
        if any(ch.isspace() for ch in values["host"]):
            raise SecretError("/secret/host", "secret_invalid", "/secret/host is invalid")
    if kind == "resend":
        try:
            addresses = parse_recipients(values["from"])
        except RecipientError:
            raise SecretError(
                "/secret/from", "secret_invalid", "/secret/from is not an email address"
            ) from None
        if len(addresses) != 1:
            raise SecretError(
                "/secret/from", "secret_invalid", "/secret/from must be exactly one address"
            )
    if kind == "discord_webhook" and _discord_match(values["url"]) is None:
        raise SecretError(
            "/secret/url", "secret_invalid", "/secret/url is not a Discord webhook URL"
        )
    if kind == "slack_webhook" and _slack_match(values["url"]) is None:
        raise SecretError("/secret/url", "secret_invalid", "/secret/url is not a Slack webhook URL")
    if kind == "telegram_bot" and not _TELEGRAM_TOKEN.fullmatch(values["token"]):
        raise SecretError(
            "/secret/token", "secret_invalid", "/secret/token is not a Telegram bot token"
        )
    if kind == "openai_compatible" and not _is_plain_http_url(values["base_url"]):
        raise SecretError(
            "/secret/base_url",
            "secret_invalid",
            "/secret/base_url must be an http or https URL with no query or fragment",
        )

    if kind == GOOGLE_SERVICE_ACCOUNT_KIND:
        key = _service_account_key(values["key_json"])
        if key.token_uri not in GOOGLE_TOKEN_URIS:
            raise SecretError(
                "/secret/key_json",
                "secret_invalid",
                "/secret/key_json: token_uri is not Google's token endpoint",
            )


def _is_plain_http_url(text: str) -> bool:
    """An http or https URL with a host, and no userinfo, query or fragment."""
    if any(ch.isspace() for ch in text):
        return False
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    has_extras = "@" in parts.netloc or parts.query or parts.fragment or "?" in text or "#" in text
    return not has_extras


def _service_account_key(key_json: str) -> ServiceAccountKey:
    try:
        return parse_service_account_key(key_json)
    except ServiceAccountKeyError as exc:
        raise SecretError(
            "/secret/key_json", "secret_invalid", f"/secret/key_json: {exc.message}"
        ) from None


def display_value(kind: str, secret: Mapping[str, str]) -> str | None:
    """A non-secret detail of a Credential, shown under its name on the Credentials page.

    The API stores it in plaintext next to the ciphertext (`credentials.display_value`), so it
    must never be, or contain, a value from `secret_values`. Tokens, keys and webhook URLs are
    secret, so their kinds have none.
    """
    if kind == GOOGLE_SERVICE_ACCOUNT_KIND:
        return _service_account_key(secret["key_json"]).client_email
    if kind in ("smtp", "imap"):
        endpoint = f"{secret['host']}:{secret['port']}"
        username = secret.get("username", "")
        return f"{username}@{endpoint}" if username else endpoint
    if kind == "openai_compatible":
        return secret["base_url"]
    if kind == "resend":
        # parse_secret keys the sender by its wire name, `from`.
        return secret["from"]
    return None


def secret_values(kind: str, secret: Mapping[str, str]) -> list[str]:
    """Every string that must never appear in output: the secret values, and for basic auth the
    joined `username:password` that Basic auth sends. The engine's redactor derives the base64
    and URL-encoded forms of each of them."""
    if kind == "bearer" or kind == "telegram_bot":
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
    if kind == "slack_webhook":
        match = _slack_match(secret["url"])
        token = match.group("token") if match is not None else ""
        return [secret["url"], token] if len(token) >= MIN_SECRET_VALUE_LENGTH else [secret["url"]]
    if kind in ("anthropic", "openai", "gemini", "openai_compatible"):
        # The key is left out when too short to redact reliably, as the SMTP password is.
        key = secret.get("api_key", "")
        return [key] if len(key) >= MIN_SECRET_VALUE_LENGTH else []
    if kind == "resend":
        return [secret["api_key"]]
    if kind == GOOGLE_SERVICE_ACCOUNT_KIND:
        # The whole key file and its private key: both would reveal the service account.
        key = _service_account_key(secret["key_json"])
        return [secret["key_json"], key.private_key]
    if kind in ("smtp", "imap"):
        # Only the password is secret. Too short a value cannot be redacted reliably (see the
        # module docstring), so it is left out.
        password = secret["password"]
        return [password] if len(password) >= MIN_SECRET_VALUE_LENGTH else []
    raise SecretError("/kind", "unknown_kind", f"unknown credential kind {kind!r}")
