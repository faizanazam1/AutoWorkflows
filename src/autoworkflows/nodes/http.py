"""HTTP Node (spec: "Node types" stories 37-38, "Retries and error classification").

Every request goes through ctx.http, the SSRF-guarded client. This module never opens a socket.
"""

import base64
import json
import uuid
from collections.abc import Mapping
from typing import Any, ClassVar, Literal
from urllib.parse import urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, Field

from autoworkflows.domain.credentials import SecretError, parse_secret
from autoworkflows.nodes.sdk import (
    Complete,
    Credential,
    CredentialUnreadable,
    ExpressionFailed,
    Fail,
    MissingCredential,
    NodeResult,
    NodeType,
    OutboundBlocked,
    OutboundTransportError,
    StepContext,
)

Method = Literal["GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"]

# Transport error kinds that a retry cannot fix.
_FATAL_TRANSPORT_KINDS = frozenset({"dns_nxdomain", "tls_invalid"})


class HttpConfig(BaseModel):
    method: Method = "GET"
    url: str
    headers: dict[str, str] = Field(default_factory=dict)
    # A dict or list is sent as JSON (with Content-Type application/json unless set). A string is
    # sent as it is. Null sends no body.
    body: Any = None
    # A JSONata Expression over {"response": {status, headers, body}}, applied to the output.
    select: str | None = None
    fail_on_status: bool = True
    timeout_s: float = Field(default=30, ge=1, le=300)
    # A stored credential (spec "Secrets"). Its kind decides how it is sent: bearer and basic set
    # Authorization, header sets the named header, query appends the parameter to the URL.
    credential_id: uuid.UUID | None = None


def _retryable_status(status: int) -> bool:
    return status in {408, 425, 429} or (500 <= status <= 599 and status not in {501, 505})


def _encode_body(body: Any, headers: dict[str, str]) -> bytes | None:
    if body is None:
        return None
    if isinstance(body, str):
        return body.encode("utf-8")
    if not any(name.lower() == "content-type" for name in headers):
        headers["Content-Type"] = "application/json"
    return json.dumps(body, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")


def _parse_body(headers: Mapping[str, str], raw: bytes) -> Any:
    """Parsed JSON when the response says it is JSON and parses, otherwise text."""
    media = headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media == "application/json" or media.endswith("+json"):
        try:
            return json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
        except ValueError:
            pass
    return raw.decode("utf-8", errors="replace")


class HttpNode(NodeType):
    type: ClassVar[str] = "http"
    version: ClassVar[int] = 1
    Config = HttpConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    expression_fields: ClassVar[tuple[str, ...]] = ("/select",)
    literal_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)
    credential_fields: ClassVar[tuple[str, ...]] = ("/credential_id",)
    # `select` runs over {"response": <output>}, so that is the only root its references may use.
    local_expression_roots: ClassVar[Mapping[str, str]] = {"/select": "response"}

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, HttpConfig)
        url = config.url
        headers = dict(config.headers)
        if config.credential_id is not None:
            bound = await _bind_credential(ctx, config.credential_id, url, headers)
            if isinstance(bound, Fail):
                return bound
            url, headers = bound

        try:
            content = _encode_body(config.body, headers)
        except ValueError as exc:
            return Fail("invalid_body", f"the body cannot be sent as JSON: {exc}")

        try:
            response = await ctx.http.request(
                config.method,
                url,
                headers=headers,
                content=content,
                timeout_s=config.timeout_s,
            )
        except OutboundBlocked as exc:
            return Fail(exc.code, exc.message, retryable=False)
        except OutboundTransportError as exc:
            return Fail(exc.kind, exc.message, retryable=exc.kind not in _FATAL_TRANSPORT_KINDS)

        host = urlsplit(response.url).hostname or ""
        if config.fail_on_status and not 200 <= response.status < 300:
            return Fail(
                f"http_{response.status}",
                f"HTTP {response.status} from {host}",
                retryable=_retryable_status(response.status),
            )

        output: Any = {
            "status": response.status,
            "headers": dict(response.headers),
            "body": _parse_body(response.headers, response.body),
        }
        if config.select is not None:
            try:
                output = await ctx.evaluate_with(config.select, {"response": output})
            except ExpressionFailed as exc:
                return Fail(exc.code, exc.message, retryable=False)
        return Complete(output=output)


async def _bind_credential(
    ctx: StepContext, credential_id: uuid.UUID, url: str, headers: dict[str, str]
) -> Fail | tuple[str, dict[str, str]]:
    """Fetch the credential and apply it to the request. Returns the new URL and headers, or the
    fatal Fail that ends the Step."""
    try:
        credential = await ctx.credentials.get(credential_id)
    except MissingCredential:
        return Fail("missing_credential", "the credential does not exist in this workspace")
    except CredentialUnreadable:
        return Fail("credential_unreadable", "the credential could not be decrypted")
    try:
        secret = parse_secret(credential.kind, credential.secret)
    except SecretError:
        return Fail("credential_unreadable", "the credential has an unexpected shape")
    return _apply_credential(credential, secret, url, headers)


def _apply_credential(
    credential: Credential, secret: dict[str, str], url: str, headers: dict[str, str]
) -> Fail | tuple[str, dict[str, str]]:
    """The binding by kind (spec "Secrets"). A credential overrides a configured header of the
    same name, so the author cannot send a second Authorization next to the credential's."""
    if credential.kind == "bearer":
        return url, _with_header(headers, "Authorization", f"Bearer {secret['token']}")
    if credential.kind == "basic":
        joined = f"{secret['username']}:{secret['password']}".encode()
        token = base64.b64encode(joined).decode("ascii")
        return url, _with_header(headers, "Authorization", f"Basic {token}")
    if credential.kind == "header":
        return url, _with_header(headers, secret["header_name"], secret["value"])
    if credential.kind == "query":
        return _with_query_param(url, secret["param"], secret["value"]), headers
    return Fail(
        "credential_kind_mismatch",
        f"a {credential.kind} credential cannot be used by an HTTP request",
        retryable=False,
    )


def _with_header(headers: dict[str, str], name: str, value: str) -> dict[str, str]:
    kept = {key: val for key, val in headers.items() if key.lower() != name.lower()}
    kept[name] = value
    return kept


def _with_query_param(url: str, param: str, value: str) -> str:
    parts = urlsplit(url)
    extra = urlencode([(param, value)])
    query = f"{parts.query}&{extra}" if parts.query else extra
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, parts.fragment))
