"""Webhook intake: POST or PUT /hooks/{token} starts a Run (ticket 34, spec "Triggers" and
"Idempotency and side effects").

The API layer calls `accept_webhook` and maps WebhookError to a problem response. This module
does the work: find the Trigger by its token, check the Workflow, read and parse the body, and
create the Run, or answer a repeat. It never imports `api` or `engine`.

Idempotency. The key comes from the Trigger's configured header if that header is present, else
from `Idempotency-Key`, else (only with dedupe_on_body) from the sha256 of the body. With a key,
a Run of the same Workflow with that key is found first. The same body hash gives the existing
Run (200). A different hash gives 409. runs.idempotency_body_hash holds the hash of every webhook
Run, so the two cases can be told apart.

Rate limiting (ticket 38). Each Trigger has a token bucket of 60 deliveries, refilled at one a
second (60 a minute). It is checked right after the Trigger is found and before the body is read,
so an over-limit delivery costs no body read, no HMAC and no Run. A refusal is 429 with
`Retry-After` in whole seconds. A delivery that is refused takes no token.
"""

import hashlib
import json
import math
import secrets
import uuid
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from autoworkflows.domain.quotas import Quotas
from autoworkflows.domain.validation import NodeCatalog
from autoworkflows.infra.crypto import DecryptionError, Keyring, credential_aad
from autoworkflows.infra.rate_limits import take_token
from autoworkflows.infra.schema import credentials, runs, triggers, workflows
from autoworkflows.infra.storage import SpaceGuard
from autoworkflows.infra.tenancy import global_transaction, tenant_transaction
from autoworkflows.runs import ConcurrencyLimitReached, RunCreationError, StorageFull, create_run
from autoworkflows.runs.quotas import QuotaExceeded
from autoworkflows.triggers.signature import HmacConfig, SignatureRefused, verify_signature

WEBHOOK_BODY_LIMIT = 1024 * 1024
# Deliveries per Trigger: a bucket of this many tokens, refilled over one minute.
MAX_IDEMPOTENCY_KEY_LENGTH = 200
IDEMPOTENCY_HEADER = "idempotency-key"
STRIPPED_HEADERS = frozenset({"cookie", "authorization"})
STRIPPED_HEADER_PREFIX = "x-forwarded-"
SUPPORTED_MEDIA_TYPES = ("application/json", "application/x-www-form-urlencoded", "text/plain")
SIGNATURE_TITLES = {
    "invalid_signature": "The request signature is missing or does not match",
    "stale_timestamp": "The request timestamp is outside the 5 minute tolerance",
}


class WebhookConfig(BaseModel):
    """Per-Trigger settings: idempotency, and optional HMAC verification (ticket 35)."""

    model_config = ConfigDict(extra="forbid")

    # A header whose value is the idempotency key, e.g. X-GitHub-Delivery.
    idempotency_header: str | None = Field(
        default=None, min_length=1, max_length=100, pattern=r"^[A-Za-z0-9-]+$"
    )
    # Opt-in: identical bodies on this Trigger's Workflow dedupe, with no header needed.
    dedupe_on_body: bool = False
    # Optional signature check on the raw body. Verified before the body is parsed.
    hmac: HmacConfig | None = None


class WebhookError(Exception):
    """An intake refusal. The API layer maps it to a problem response with the same code.

    `detail`, `headers` and `extra` carry the members of a problem response that need them
    (a quota refusal's `quota`, `limit`, `resets_at` and `Retry-After`).
    """

    def __init__(
        self,
        status: int,
        code: str,
        title: str,
        *,
        detail: str | None = None,
        headers: dict[str, str] | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{status} {code}: {title}")
        self.status = status
        self.code = code
        self.title = title
        self.detail = detail
        self.headers = headers
        self.extra = extra or {}


@dataclass(frozen=True)
class WebhookTarget:
    trigger_id: uuid.UUID
    workspace_id: uuid.UUID
    workflow_id: uuid.UUID
    config: WebhookConfig


@dataclass(frozen=True)
class WebhookResult:
    run_id: uuid.UUID
    created: bool


def new_webhook_token() -> str:
    """32 random bytes, base64url. A URL capability, so it is shown to the author."""
    return secrets.token_urlsafe(32)


async def locate_webhook(engine: AsyncEngine, token: str) -> WebhookTarget | None:
    """Find the webhook Trigger for a token. Uses the SELECT-only webhook_token_lookup policy."""
    async with global_transaction(engine) as conn:
        await conn.execute(
            text("SELECT set_config('app.webhook_token', :token, true)"), {"token": token}
        )
        row = (
            (
                await conn.execute(
                    select(
                        triggers.c.id,
                        triggers.c.workspace_id,
                        triggers.c.workflow_id,
                        triggers.c.config,
                    ).where(triggers.c.webhook_token == token, triggers.c.kind == "webhook")
                )
            )
            .mappings()
            .one_or_none()
        )
    if row is None:
        return None
    return WebhookTarget(
        trigger_id=row["id"],
        workspace_id=row["workspace_id"],
        workflow_id=row["workflow_id"],
        config=WebhookConfig.model_validate(row["config"]),
    )


async def _check_workflow_available(
    conn: AsyncConnection, workflow_id: uuid.UUID, *, lock: bool
) -> None:
    """Refuse (410) unless the Workflow is live, enabled and published. `lock` takes FOR UPDATE,
    so a concurrent disable or archive waits until the Run is created. It is FOR NO KEY UPDATE,
    not FOR SHARE, because create_run takes the same lock in this transaction (ticket 30)."""
    query = select(
        workflows.c.enabled, workflows.c.archived_at, workflows.c.active_version_id
    ).where(workflows.c.id == workflow_id)
    if lock:
        query = query.with_for_update(key_share=True)
    row = (await conn.execute(query)).one_or_none()
    if (
        row is None
        or row.archived_at is not None
        or not row.enabled
        or row.active_version_id is None
    ):
        raise WebhookError(410, "workflow_unavailable", "The workflow is not running webhooks")


async def read_body(stream: AsyncIterator[bytes], content_length: str | None) -> bytes:
    """Read at most 1 MiB. A declared Content-Length over the cap is refused before reading."""
    declared = content_length.strip() if content_length is not None else ""
    if declared.isdigit() and int(declared) > WEBHOOK_BODY_LIMIT:
        raise WebhookError(413, "payload_too_large", "The request body is over 1 MiB")
    chunks: list[bytes] = []
    total = 0
    async for chunk in stream:
        total += len(chunk)
        if total > WEBHOOK_BODY_LIMIT:
            raise WebhookError(413, "payload_too_large", "The request body is over 1 MiB")
        chunks.append(chunk)
    return b"".join(chunks)


def _reject_constant(name: str) -> Any:
    # NaN and Infinity are not JSON, and jsonb cannot store them.
    raise ValueError(f"{name} is not allowed in JSON")


def _decode_text(raw: bytes, code: str) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise WebhookError(400, code, "The request body is not valid UTF-8") from exc


def _collapse(pairs: list[tuple[str, str]]) -> dict[str, str | list[str]]:
    """Key to value. A key that repeats gives a list of its values, in order."""
    out: dict[str, str | list[str]] = {}
    for key, value in pairs:
        if key not in out:
            out[key] = value
            continue
        existing = out[key]
        if isinstance(existing, list):
            existing.append(value)
        else:
            out[key] = [existing, value]
    return out


def parse_body(content_type: str | None, raw: bytes) -> Any:
    """Parse by media type (parameters ignored). Anything else is 415."""
    media = (content_type or "").split(";", 1)[0].strip().lower()
    if media == "application/json":
        if not raw.strip():
            return None
        text_body = _decode_text(raw, "invalid_json")
        try:
            return json.loads(text_body, parse_constant=_reject_constant)
        except (ValueError, RecursionError) as exc:
            raise WebhookError(400, "invalid_json", "The request body is not valid JSON") from exc
    if media == "application/x-www-form-urlencoded":
        form_text = _decode_text(raw, "invalid_form")
        return _collapse(parse_qsl(form_text, keep_blank_values=True))
    if media == "text/plain":
        return _decode_text(raw, "invalid_text")
    raise WebhookError(
        415,
        "unsupported_media_type",
        "Content type must be application/json, application/x-www-form-urlencoded or text/plain",
    )


def trigger_headers(headers: Mapping[str, str]) -> dict[str, str]:
    """Request headers for the Run, lowercased, without credentials or proxy metadata."""
    out: dict[str, str] = {}
    for name, value in headers.items():
        lowered = name.lower()
        if lowered in STRIPPED_HEADERS or lowered.startswith(STRIPPED_HEADER_PREFIX):
            continue
        out[lowered] = value
    return out


def _idempotency_key(
    config: WebhookConfig, headers: Mapping[str, str], body_hash: str
) -> str | None:
    candidates: list[str] = []
    if config.idempotency_header is not None:
        candidates.append(headers.get(config.idempotency_header.lower(), ""))
    candidates.append(headers.get(IDEMPOTENCY_HEADER, ""))
    for value in candidates:
        key = value.strip()
        if key:
            if len(key) > MAX_IDEMPOTENCY_KEY_LENGTH:
                raise WebhookError(
                    400,
                    "invalid_idempotency_key",
                    "The idempotency key is longer than 200 characters",
                )
            return key
    if config.dedupe_on_body:
        return f"body:{body_hash}"
    return None


async def _existing_by_key(
    conn: AsyncConnection, workflow_id: uuid.UUID, key: str
) -> RowMapping | None:
    return (
        (
            await conn.execute(
                select(runs.c.id, runs.c.idempotency_body_hash).where(
                    runs.c.workflow_id == workflow_id, runs.c.idempotency_key == key
                )
            )
        )
        .mappings()
        .one_or_none()
    )


def _repeat(existing: RowMapping, body_hash: str) -> WebhookResult:
    if existing["idempotency_body_hash"] != body_hash:
        raise WebhookError(
            409,
            "idempotency_key_reused",
            "This idempotency key was used with a different request body",
        )
    return WebhookResult(run_id=existing["id"], created=False)


async def _signing_secret(
    conn: AsyncConnection, keyring: Keyring, workspace_id: uuid.UUID, credential_id: uuid.UUID
) -> str | None:
    """The signing secret: the `token` of a bearer credential in this Workspace. Returns None
    when the credential is gone, is not bearer, or does not decrypt, so the caller fails closed.
    A bearer credential is used because it holds exactly one secret string."""
    row = (
        await conn.execute(
            select(
                credentials.c.kind,
                credentials.c.key_version,
                credentials.c.nonce,
                credentials.c.ciphertext,
            ).where(
                credentials.c.id == credential_id,
                credentials.c.workspace_id == workspace_id,
            )
        )
    ).one_or_none()
    if row is None or row.kind != "bearer":
        return None
    try:
        plaintext = keyring.decrypt(
            row.key_version,
            row.nonce,
            row.ciphertext,
            credential_aad(workspace_id, credential_id),
        )
        token = json.loads(plaintext)["token"]
    except (DecryptionError, ValueError, KeyError, TypeError):
        return None
    return token if isinstance(token, str) else None


async def _verify_signature(
    engine: AsyncEngine,
    keyring: Keyring,
    target: WebhookTarget,
    hmac_config: HmacConfig,
    headers: Mapping[str, str],
    raw: bytes,
) -> None:
    """Refuse (401) a delivery whose signature is missing, wrong or stale. Reads the secret and
    the clock under RLS. Nothing about the expected signature leaves this function."""
    async with tenant_transaction(engine, target.workspace_id) as conn:
        secret = await _signing_secret(
            conn, keyring, target.workspace_id, hmac_config.credential_id
        )
        now = (await conn.execute(text("SELECT app_now()"))).scalar_one()
    if secret is None:
        raise WebhookError(401, "invalid_signature", SIGNATURE_TITLES["invalid_signature"])
    try:
        verify_signature(hmac_config, secret, headers, raw, now)
    except SignatureRefused as exc:
        raise WebhookError(401, exc.code, SIGNATURE_TITLES[exc.code]) from None


async def _take_delivery_token(
    engine: AsyncEngine, target: WebhookTarget, per_minute: int
) -> float | None:
    """Take one delivery token from the Trigger's bucket, which holds `per_minute` tokens (the
    `webhook_per_min` quota). None when taken, otherwise the seconds until the next one is due."""
    async with tenant_transaction(engine, target.workspace_id) as conn:
        return await take_token(
            conn,
            target.workspace_id,
            f"webhook:{target.trigger_id}",
            capacity=per_minute,
            per_seconds=60.0,
        )


async def accept_webhook(
    engine: AsyncEngine,
    catalog: NodeCatalog,
    quotas: Quotas,
    *,
    keyring: Keyring,
    space: SpaceGuard,
    token: str,
    method: str,
    headers: Mapping[str, str],
    query_pairs: list[tuple[str, str]],
    stream: AsyncIterator[bytes],
) -> WebhookResult:
    """Handle one delivery to /hooks/{token}. Raises WebhookError for every refusal."""
    target = await locate_webhook(engine, token)
    if target is None:
        raise WebhookError(404, "unknown_webhook", "No webhook matches this URL")

    async with tenant_transaction(engine, target.workspace_id) as conn:
        await _check_workflow_available(conn, target.workflow_id, lock=False)

    wait_s = await _take_delivery_token(engine, target, quotas.webhook_per_min)
    if wait_s is not None:
        retry_after = max(1, math.ceil(wait_s))
        raise WebhookError(
            429,
            "rate_limited",
            "This webhook is receiving too many requests",
            detail=f"At most {quotas.webhook_per_min} deliveries a minute are accepted.",
            headers={"Retry-After": str(retry_after)},
        )

    raw = await read_body(stream, headers.get("content-length"))
    # Verified on the raw bytes, before parsing, and before any key or Run is recorded.
    if target.config.hmac is not None:
        await _verify_signature(engine, keyring, target, target.config.hmac, headers, raw)
    body = parse_body(headers.get("content-type"), raw)
    body_hash = hashlib.sha256(raw).hexdigest()
    payload = {
        "body": body,
        "headers": trigger_headers(headers),
        "query": _collapse(query_pairs),
        "method": method,
    }
    key = _idempotency_key(target.config, headers, body_hash)

    async with tenant_transaction(engine, target.workspace_id) as conn:
        await _check_workflow_available(conn, target.workflow_id, lock=True)
        if key is not None:
            existing = await _existing_by_key(conn, target.workflow_id, key)
            if existing is not None:
                return _repeat(existing, body_hash)
        try:
            # A savepoint, so a lost race on the key can be looked up afterwards.
            async with conn.begin_nested():
                run_id = await create_run(
                    conn,
                    workspace_id=target.workspace_id,
                    workflow_id=target.workflow_id,
                    trigger_kind="webhook",
                    trigger_payload=payload,
                    catalog=catalog,
                    quotas=quotas,
                    space=space,
                    idempotency_key=key,
                )
                await conn.execute(
                    update(runs).where(runs.c.id == run_id).values(idempotency_body_hash=body_hash)
                )
        except RunCreationError as exc:
            raise WebhookError(410, "workflow_unavailable", exc.message) from exc
        except ConcurrencyLimitReached as exc:
            raise WebhookError(
                429, "concurrency_limit", "Concurrency limit reached", detail=exc.message
            ) from exc
        except StorageFull as exc:
            raise WebhookError(
                503, "storage_full", "The database is full", detail=exc.message
            ) from exc
        except QuotaExceeded as exc:
            raise WebhookError(
                429,
                "quota_exceeded",
                exc.title(),
                detail=exc.detail(),
                headers=exc.headers() or None,
                extra=exc.body(),
            ) from exc
        except IntegrityError:
            # Only the idempotency key can collide with a fresh id, so a violation is a repeat.
            if key is None:
                raise
            existing = await _existing_by_key(conn, target.workflow_id, key)
            if existing is None:
                raise
            return _repeat(existing, body_hash)
    return WebhookResult(run_id=run_id, created=True)
