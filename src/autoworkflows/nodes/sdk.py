"""Node SDK: the declarations every Node type makes (spec: "Node plugin interface").

The declarations, the result types an executor returns (Complete, Fail, Suspend) and the
StepContext it receives. Executors never touch the database or the clock: the engine builds the
context and stores the result. Nodes import only the domain, pydantic and the standard library,
so this file must stay free of infra, api and engine imports.
"""

import uuid
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, ClassVar, Literal, Protocol

from pydantic import BaseModel, Field

from autoworkflows.domain.email_delivery import EmailDelivery

PortName = str

# Widget markers the editor reads from a config field's JSON Schema (ticket 44). The frontend picks
# a custom form widget from them, never from a Node type's name, so a new Node type needs no
# frontend change. Only the markers below are understood; a field with none gets the default widget.
WIDGET_KEY = "x-aw-widget"
CREDENTIAL_KINDS_KEY = "x-aw-credential-kinds"
WIDGET_TEMPLATE = "template"
WIDGET_EXPRESSION = "expression"
WIDGET_CREDENTIAL = "credential"
WIDGET_WORKFLOW = "workflow"


def template_field(*, default: Any = ..., **kwargs: Any) -> Any:
    """A string field whose `{{ }}` placeholders the editor autocompletes and previews."""
    return Field(default, json_schema_extra={WIDGET_KEY: WIDGET_TEMPLATE}, **kwargs)


def expression_field(*, default: Any = ..., **kwargs: Any) -> Any:
    """A raw JSONata Expression field (also listed in the Node type's expression_fields)."""
    return Field(default, json_schema_extra={WIDGET_KEY: WIDGET_EXPRESSION}, **kwargs)


def credential_field(kinds: tuple[str, ...], *, default: Any = None, **kwargs: Any) -> Any:
    """A credential id field. The editor offers the Workspace's credentials of these kinds only."""
    extra = {WIDGET_KEY: WIDGET_CREDENTIAL, CREDENTIAL_KINDS_KEY: list(kinds)}
    # Without a title the editor would label the field "Credential Id", from its name.
    kwargs.setdefault("title", "Credential")
    return Field(default, json_schema_extra=extra, **kwargs)


def body_workflow_field(*, default: Any = ..., **kwargs: Any) -> Any:
    """A Workflow id field: a Body Workflow the editor offers as a picker (ticket 44). The id is
    a literal, never a Template, and the publish pins its active version (ADR-0009)."""
    return Field(default, json_schema_extra={WIDGET_KEY: WIDGET_WORKFLOW}, **kwargs)


# Alias for the config model class. NodeType has a class variable named `type`, which shadows
# the builtin inside its class body, so the annotation below cannot spell type[...] directly.
ConfigModel = type[BaseModel]

# The implicit port every Node has. Always valid for an Edge; not listed in `ports`.
ERROR_PORT: PortName = "error"


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 4
    base_delay_s: float = 2.0
    max_delay_s: float = 300.0


@dataclass(frozen=True)
class Complete:
    """The Step succeeded and emitted `port`. Its output is stored and feeds downstream Steps."""

    output: Any = None
    port: PortName = "main"


@dataclass(frozen=True)
class Fail:
    """The Step failed. A retryable failure is retried while Attempts remain (spec "Retries and
    error classification"); otherwise it is routed by an error edge, or is Unhandled.

    `retry_after_s` is the server's Retry-After in seconds. The engine waits the larger of it and
    the backoff, and fails the Step as rate_limited_too_long when it is over 15 minutes."""

    error_class: str
    message: str
    retryable: bool = False
    retry_after_s: float | None = None


class ExpressionFailed(Exception):
    """A JSONata Expression the executor asked for failed. The engine fails the Step fatally
    with `code` as its error_class (spec: "Expressions and Templates")."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ApprovalRequest:
    """An approval a person must decide (ticket 50). The engine records it as a pending approval
    of the Step, shown to approvers with `message` (already rendered). It resumes the Step with
    `ctx.resume` = {reason: "decision", payload: {decision, comment, decided_by, decided_at}}."""

    message: str | None = None


@dataclass(frozen=True)
class Suspend:
    """The Step waits (ticket 48). `wake_at_s` is seconds from now on the database clock; the
    Step is claimed again then, and the executor is called with `ctx.resume` set to the timer
    reason. `state` is stored with the Step and handed back as `ctx.state`.

    `resume_token` (ticket 49) asks the engine for a one-time resume URL: it generates the token,
    stores only its hash, and wakes the Step when POST /hooks/resume/{token} arrives, with
    `ctx.resume` set to the webhook reason and the body. With a token, `wake_at_s` is an optional
    timeout. Without one, a Suspend needs a wake time, or the Step fails as invalid_suspend.
    `approval` (ticket 50) records a pending approval for the Step, decided through the API. It
    needs no token: the decision is the resume. Its `wake_at_s` is an optional timeout.
    `spawn_children` belongs to a later ticket (Loop, Sub-workflow) and fails the Step as
    unsupported_suspend."""

    wake_at_s: float | None = None
    resume_token: bool = False
    spawn_children: Any = None
    state: Any = None
    approval: ApprovalRequest | None = None


NodeResult = Complete | Fail | Suspend


LogLevel = Literal["debug", "info", "warning", "error"]


class LogSink(Protocol):
    """What StepContext.log is. Synchronous: the engine buffers lines and flushes them as Run
    events (engine/logs.py). Lines past the per-Attempt limit are dropped."""

    def __call__(self, message: str, *, level: LogLevel = "info") -> None: ...


def _discard_log(message: str, *, level: LogLevel = "info") -> None:
    """The log sink of a context built outside the engine (unit tests of a Node)."""
    del message, level


@dataclass(frozen=True)
class HttpResponse:
    """A response from the SSRF-guarded client. Header names are lowercased."""

    status: int
    headers: Mapping[str, str]
    body: bytes
    url: str


class OutboundBlocked(Exception):
    """The guard refused the request. `code` is ssrf_blocked, too_many_redirects or
    response_too_large, and the Step fails fatally with that code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class OutboundTransportError(Exception):
    """The request failed on the wire. `kind` is the error class (connect_refused, dns_nxdomain,
    tls_invalid, ...) and decides whether the Step is retried."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


class HttpClientPort(Protocol):
    """The outbound HTTP client a Node sees. The engine adapts the SSRF-guarded client to it."""

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        content: bytes | None,
        timeout_s: float,
    ) -> HttpResponse: ...


class _NoHttp:
    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        content: bytes | None,
        timeout_s: float,
    ) -> HttpResponse:
        raise RuntimeError("this StepContext was built without an HTTP client")


async def _no_evaluate_with(expr: str, data: Any) -> Any:
    raise RuntimeError("this StepContext was built without an expression evaluator")


@dataclass(frozen=True)
class Credential:
    """A decrypted credential. `kind` is one of the spec's kinds; `secret` holds the fields of
    that kind (for example {token} for bearer). It is valid only inside the Attempt that asked."""

    kind: str
    secret: Mapping[str, str]


class MissingCredential(Exception):
    """No credential with that id in the Step's Workspace. The Step fails fatally with
    `missing_credential`."""


class CredentialUnreadable(Exception):
    """The stored secret does not decrypt (a wrong key, or a row that was changed). The Step
    fails fatally with `credential_unreadable`."""


class CredentialTokenError(Exception):
    """An access token could not be issued for a google_service_account Credential. The Step
    fails with `error_class`, and retries when `retryable` (spec "Retries and error
    classification"). The message carries no secret value."""

    def __init__(
        self,
        error_class: str,
        message: str,
        *,
        retryable: bool,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(message)
        self.error_class = error_class
        self.message = message
        self.retryable = retryable
        self.retry_after_s = retry_after_s


class CredentialsPort(Protocol):
    """Reads credentials for the Step's Workspace, under RLS (ADR-0005). The engine decrypts
    them and registers their values with the Attempt's redactor before returning them.

    `access_token` returns a bearer token for a google_service_account Credential: the engine
    exchanges a signed JWT for it, caches it, and registers it with the redactor. It raises
    MissingCredential, CredentialUnreadable or CredentialTokenError."""

    async def get(self, credential_id: uuid.UUID) -> Credential: ...

    async def access_token(self, credential_id: uuid.UUID) -> str: ...


class _NoCredentials:
    async def get(self, credential_id: uuid.UUID) -> Credential:
        raise RuntimeError("this StepContext was built without a credentials port")

    async def access_token(self, credential_id: uuid.UUID) -> str:
        raise RuntimeError("this StepContext was built without a credentials port")


_NO_CREDENTIALS: CredentialsPort = _NoCredentials()


@dataclass(frozen=True)
class SideEffectRecord:
    """What is recorded under a key. `done` is True once the action completed, and `result` is
    what it recorded then. A Step whose record is done returns `result` and does not act again."""

    done: bool
    result: Any = None


class SideEffectPort(Protocol):
    """Records non-idempotent actions under the Lineage key (spec "Idempotency and side effects").

    `begin` returns the current record, creating a pending one when there is none. `finish`
    marks the key done with its result. The engine stores both under the Step's Workspace."""

    async def begin(self, key: str, kind: str) -> SideEffectRecord: ...

    async def finish(self, key: str, result: Any) -> None: ...


class EmailRefused(Exception):
    """The email cannot be sent as asked (a bad recipient, a wrong Credential kind). The Step fails
    fatally with `code`."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class EmailFailed(Exception):
    """The provider did not accept the email. Retryable failures follow the retry rules."""

    def __init__(
        self,
        error_class: str,
        message: str,
        *,
        retryable: bool,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(message)
        self.error_class = error_class
        self.message = message
        self.retryable = retryable
        self.retry_after_s = retry_after_s


@dataclass(frozen=True)
class EmailReceipt:
    message_id: str | None
    # How the message left the service: smtp, brevo or logged (domain/email_delivery.py).
    delivery: EmailDelivery


SmtpSecurity = Literal["none", "starttls", "ssl"]


@dataclass(frozen=True)
class SmtpServer:
    """The SMTP server of an `smtp` Credential, as the Email Node hands it to the engine.
    `security` is none, starttls or ssl; an empty `username` means no login."""

    host: str
    port: int
    username: str
    password: str
    security: SmtpSecurity


@dataclass(frozen=True)
class ResendServer:
    """The Resend API key of a `resend` Credential, as the Email Node hands it to the engine
    (ticket 05). `from_address` is the sender every message of the Credential goes out from."""

    api_key: str
    from_address: str


class EmailPort(Protocol):
    """Sends one email to `to` (spec "Email"): through `smtp` or `resend` when given, otherwise
    through the engine's own sender (Brevo with a key, the log without). `idempotency_key` is the
    Step's Lineage key; the provider uses it to refuse a second delivery of the same send. Raises
    EmailRefused or EmailFailed."""

    async def send(
        self,
        subject: str,
        text: str,
        *,
        to: tuple[str, ...],
        smtp: SmtpServer | None = None,
        resend: ResendServer | None = None,
        idempotency_key: str | None = None,
    ) -> EmailReceipt: ...


class _NoSideEffects:
    async def begin(self, key: str, kind: str) -> SideEffectRecord:
        raise RuntimeError("this StepContext was built without a side-effect port")

    async def finish(self, key: str, result: Any) -> None:
        raise RuntimeError("this StepContext was built without a side-effect port")


class _NoEmail:
    async def send(
        self,
        subject: str,
        text: str,
        *,
        to: tuple[str, ...],
        smtp: SmtpServer | None = None,
        resend: ResendServer | None = None,
        idempotency_key: str | None = None,
    ) -> EmailReceipt:
        raise RuntimeError("this StepContext was built without an email port")


_NO_SIDE_EFFECTS: SideEffectPort = _NoSideEffects()
_NO_EMAIL: EmailPort = _NoEmail()


_NO_HTTP: HttpClientPort = _NoHttp()


@dataclass(frozen=True)
class StepContext:
    """Everything an executor may read about the Step it runs.

    `steps` maps each Node key of the Run to {"output": ...}. The output is None unless that
    Step has succeeded. `trigger` is the Run's trigger payload.

    `resume` is None until the Step has suspended. After a Suspend whose wake time passed it is
    `{"reason": "timer", "payload": None}`, and it stays set until the Step completes, fails for
    good or suspends again. `state` is the value the suspending call returned in Suspend.state
    (None before any suspend).

    `evaluate` evaluates a raw JSONata Expression against this Step's data, {trigger, steps}.
    It returns None when the expression is undefined, and raises ExpressionFailed on error.

    `evaluate_with(expr, data)` evaluates an Expression against arbitrary data, with the same
    rules. `http` is the guarded client (spec "Outbound integrations and protection").
    """

    run_id: uuid.UUID
    step_id: uuid.UUID
    workspace_id: uuid.UUID
    node_key: str
    attempt: int
    idempotency_key: str
    trigger: Any
    steps: Mapping[str, Mapping[str, Any]]
    evaluate: Callable[[str], Awaitable[Any]]
    resume: dict[str, Any] | None = None
    state: Any = None
    log: LogSink = _discard_log
    http: HttpClientPort = _NO_HTTP
    evaluate_with: Callable[[str, Any], Awaitable[Any]] = _no_evaluate_with
    credentials: CredentialsPort = _NO_CREDENTIALS
    side_effect: SideEffectPort = _NO_SIDE_EFFECTS
    email: EmailPort = _NO_EMAIL


class NodeType(ABC):
    """Base class for Node types. Subclasses set the class attributes and implement execute."""

    type: ClassVar[str]
    version: ClassVar[int]
    Config: ClassVar[ConfigModel]
    ports: ClassVar[tuple[PortName, ...]] = ("main",)
    # JSON pointers (relative to config) of fields holding a raw JSONata Expression, such as a
    # Transform's "/expression". They are parsed and reference-checked, never scanned for {{ }}.
    expression_fields: ClassVar[tuple[str, ...]] = ()
    # JSON pointers of config fields that are never Templates, so `{{ }}` in them stays literal
    # (and then fails validation). A credential id is one: a Template could otherwise pick a
    # credential from the trigger payload.
    literal_fields: ClassVar[tuple[str, ...]] = ()
    # JSON pointers of config fields that hold a credential id. The API scans the Workflows'
    # graphs with these to show what uses a credential (spec story 86).
    credential_fields: ClassVar[tuple[str, ...]] = ()
    # JSON pointers of config fields holding the id of a Body Workflow (ADR-0009). Publish pins
    # each one to that Workflow's active version, and checks for cycles and depth.
    body_workflow_fields: ClassVar[tuple[str, ...]] = ()
    # Expression fields evaluated against data the Node builds itself, not the Run's Steps:
    # pointer -> the root that data sits under. The HTTP Node's "/select" maps to "response",
    # so its references are checked against that root alone. Keys must also be in expression_fields.
    local_expression_roots: ClassVar[Mapping[str, str]] = {}
    default_retry: ClassVar[RetryPolicy] = RetryPolicy()
    # The outbound token bucket a Step draws on before its Attempt begins (spec "Outbound
    # integrations and protection"): `rate_limit_for(config)` is (capacity, per_seconds), and
    # `rate_limit_key(config)` names the bucket within the Workspace, or None for no bucket. An
    # empty bucket defers the Step (engine-design.md "Attempt begin"); it spends no Attempt. Only
    # destinations that enforce their own limit have one (Discord), or a Node whose config asks for
    # one (HTTP `rate_limit_per_min`). A Node type whose capacity depends on its config overrides
    # rate_limit_for; the default returns the class attribute `rate_limit`.
    rate_limit: ClassVar[tuple[int, float] | None] = None

    @classmethod
    def rate_limit_for(cls, config: BaseModel) -> tuple[int, float] | None:
        """The bucket's (capacity, per_seconds) for this resolved, validated config, or None."""
        del config
        return cls.rate_limit

    @classmethod
    def rate_limit_key(cls, config: BaseModel) -> str | None:
        """The bucket key for this resolved, validated config, or None when it draws on none."""
        del config
        return None

    @abstractmethod
    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        """Return exactly one of Complete, Fail or Suspend. `config` is a validated Config."""
        raise NotImplementedError
