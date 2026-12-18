"""The credentials port of one Attempt: read under RLS, decrypt, and register with the redactor.

ADR-0005: an executor that reads tenant data uses the aw_api engine with the Step's Workspace
set, so RLS applies. The decryption uses the keyring, and the AAD binds the ciphertext to its
row. Before a secret is handed to the executor, its values go to the Attempt's redactor, so
nothing the executor does with it can reach a log, error, input or output unscrubbed.

`access_token` (ticket 07) turns a google_service_account Credential into a bearer token. It
signs a JWT with the key (domain/google_jwt.py), posts it to the key's token_uri through the
guarded client, and caches the answer per process until five minutes before it expires. The
cache entry is keyed by the Credential's updated_at, so editing the Credential forces a new
exchange. Each entry has an asyncio.Lock, so Steps that need a token at the same time make one
exchange. Nothing is written to the database: a token is a secret, and each process may fetch
its own (ticket 07, decision 3). The clock is the database's (ADR-0008): `now` is read in the
same query as the row.
"""

import asyncio
import json
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast
from urllib.parse import urlencode

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.domain.credentials import (
    GOOGLE_SERVICE_ACCOUNT_KIND,
    SecretError,
    parse_secret,
    secret_values,
)
from autoworkflows.domain.google_jwt import (
    GRANT_TYPE,
    ServiceAccountKey,
    ServiceAccountKeyError,
    build_assertion,
    parse_service_account_key,
)
from autoworkflows.domain.retries import parse_retry_after, transport_error_retryable
from autoworkflows.engine.redaction import Redactor
from autoworkflows.infra.crypto import DecryptionError, Keyring, credential_aad
from autoworkflows.infra.schema import credentials
from autoworkflows.infra.tenancy import tenant_transaction
from autoworkflows.nodes.sdk import (
    Credential,
    CredentialTokenError,
    CredentialUnreadable,
    HttpClientPort,
    MissingCredential,
    OutboundBlocked,
    OutboundTransportError,
)

TOKEN_TIMEOUT_S = 15.0
# A token is refreshed this long before Google says it expires.
TOKEN_REFRESH_MARGIN = timedelta(minutes=5)
_MAX_DETAIL_CHARS = 300


@dataclass
class _Entry:
    """The cached token of one Credential at one updated_at. `lock` serialises the exchange."""

    updated_at: datetime
    lock: asyncio.Lock
    token: str | None = None
    refresh_at: datetime | None = None


# One entry per Credential id, for the life of the process. Replacing an entry (its Credential was
# edited) drops the old token, so the map holds at most one token per Credential.
_ENTRIES: dict[uuid.UUID, _Entry] = {}


class EngineCredentials:
    """CredentialsPort for one Attempt. Built per Attempt, so its redactor is the Attempt's."""

    def __init__(
        self,
        api_engine: AsyncEngine,
        keyring: Keyring,
        redactor: Redactor,
        workspace_id: uuid.UUID,
        http: HttpClientPort,
    ) -> None:
        self._api_engine = api_engine
        self._keyring = keyring
        self._redactor = redactor
        self._workspace_id = workspace_id
        self._http = http

    async def get(self, credential_id: uuid.UUID) -> Credential:
        async with tenant_transaction(self._api_engine, self._workspace_id) as conn:
            row = (
                await conn.execute(
                    select(
                        credentials.c.kind,
                        credentials.c.key_version,
                        credentials.c.nonce,
                        credentials.c.ciphertext,
                    ).where(
                        credentials.c.id == credential_id,
                        credentials.c.workspace_id == self._workspace_id,
                    )
                )
            ).one_or_none()
        if row is None:
            raise MissingCredential(str(credential_id))
        return self._open(credential_id, row.kind, row.key_version, row.nonce, row.ciphertext)

    async def access_token(self, credential_id: uuid.UUID) -> str:
        async with tenant_transaction(self._api_engine, self._workspace_id) as conn:
            row = (
                await conn.execute(
                    select(
                        credentials.c.kind,
                        credentials.c.updated_at,
                        credentials.c.key_version,
                        credentials.c.nonce,
                        credentials.c.ciphertext,
                        func.app_now().label("now"),
                    ).where(
                        credentials.c.id == credential_id,
                        credentials.c.workspace_id == self._workspace_id,
                    )
                )
            ).one_or_none()
        if row is None:
            raise MissingCredential(str(credential_id))
        credential = self._open(credential_id, row.kind, row.key_version, row.nonce, row.ciphertext)
        if credential.kind != GOOGLE_SERVICE_ACCOUNT_KIND:
            raise CredentialTokenError(
                "credential_kind_mismatch",
                f"a {credential.kind} credential has no access token",
                retryable=False,
            )
        try:
            key = parse_service_account_key(credential.secret["key_json"])
        except ServiceAccountKeyError:
            raise CredentialUnreadable(str(credential_id)) from None

        token = await self._token(
            credential_id,
            row.updated_at,
            row.now,
            key,
            credential.secret["scopes"],
        )
        # Registered on every call: the redactor belongs to this Attempt, not to the cache.
        self._redactor.register([token])
        return token

    def _open(
        self, credential_id: uuid.UUID, kind: str, key_version: str, nonce: bytes, ciphertext: bytes
    ) -> Credential:
        aad = credential_aad(self._workspace_id, credential_id)
        try:
            plaintext = self._keyring.decrypt(key_version, nonce, ciphertext, aad)
            secret = parse_secret(kind, json.loads(plaintext))
            values = secret_values(kind, secret)
        except (DecryptionError, SecretError, ValueError):
            # The message names no value: a decryption failure must not hint at the plaintext.
            raise CredentialUnreadable(str(credential_id)) from None
        # Registered before the executor sees the secret, so every later output is scrubbed.
        self._redactor.register(values)
        return Credential(kind=kind, secret=secret)

    async def _token(
        self,
        credential_id: uuid.UUID,
        updated_at: datetime,
        now: datetime,
        key: ServiceAccountKey,
        scopes: str,
    ) -> str:
        entry = _entry(credential_id, updated_at)
        if _fresh(entry, now):
            return _token_of(entry)
        async with entry.lock:
            # Another Step may have exchanged while this one waited for the lock.
            if _fresh(entry, now):
                return _token_of(entry)
            token, expires_in = await self._exchange(key, scopes, now)
            entry.token = token
            entry.refresh_at = now + timedelta(seconds=expires_in) - TOKEN_REFRESH_MARGIN
            return token

    async def _exchange(
        self, key: ServiceAccountKey, scopes: str, now: datetime
    ) -> tuple[str, int]:
        """Trade a signed assertion for an access token. Returns (token, expires_in seconds)."""
        assertion = build_assertion(key, scopes=scopes, now=int(now.timestamp()))
        body = urlencode({"grant_type": GRANT_TYPE, "assertion": assertion}).encode("ascii")
        try:
            response = await self._http.request(
                "POST",
                key.token_uri,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                content=body,
                timeout_s=TOKEN_TIMEOUT_S,
            )
        except OutboundBlocked as exc:
            raise CredentialTokenError(exc.code, exc.message, retryable=False) from None
        except OutboundTransportError as exc:
            raise CredentialTokenError(
                exc.kind, exc.message, retryable=transport_error_retryable(exc.kind)
            ) from None
        if 200 <= response.status < 300:
            return _token_answer(response.body)
        raise _refusal(response.status, response.headers.get("retry-after"), response.body)


def _entry(credential_id: uuid.UUID, updated_at: datetime) -> _Entry:
    entry = _ENTRIES.get(credential_id)
    if entry is None or entry.updated_at != updated_at:
        entry = _Entry(updated_at=updated_at, lock=asyncio.Lock())
        _ENTRIES[credential_id] = entry
    return entry


def _fresh(entry: _Entry, now: datetime) -> bool:
    return entry.token is not None and entry.refresh_at is not None and now < entry.refresh_at


def _token_of(entry: _Entry) -> str:
    assert entry.token is not None  # _fresh checked it
    return entry.token


def _json_object(raw: bytes) -> dict[str, Any] | None:
    try:
        value: Any = json.loads(raw.decode("utf-8"))
    except ValueError:
        return None
    return cast(dict[str, Any], value) if isinstance(value, dict) else None


def _token_answer(body: bytes) -> tuple[str, int]:
    parsed = _json_object(body)
    token = parsed.get("access_token") if parsed is not None else None
    expires_in = parsed.get("expires_in") if parsed is not None else None
    if (
        not isinstance(token, str)
        or token == ""
        or not isinstance(expires_in, int)
        or isinstance(expires_in, bool)
        or expires_in <= 0
    ):
        raise CredentialTokenError(
            "google_auth_failed",
            "Google's token answer held no access token",
            retryable=False,
        )
    return token, expires_in


def _refusal(status: int, retry_after: str | None, body: bytes) -> CredentialTokenError:
    """Google's answer to a failed exchange. Rate limits and server errors are retried; any other
    refusal (an invalid_grant from a revoked or skewed key, say) ends the Step, with Google's own
    description of it, which names no secret."""
    if status == 429 or status >= 500:
        return CredentialTokenError(
            "google_auth_unavailable",
            f"Google's token endpoint answered HTTP {status}",
            retryable=True,
            retry_after_s=parse_retry_after(retry_after),
        )
    parsed = _json_object(body)
    detail = ""
    if parsed is not None:
        description = parsed.get("error_description") or parsed.get("error")
        if isinstance(description, str):
            detail = f": {description[:_MAX_DETAIL_CHARS]}"
    return CredentialTokenError(
        "google_auth_failed",
        f"Google refused the service account key (HTTP {status}){detail}",
        retryable=False,
    )
