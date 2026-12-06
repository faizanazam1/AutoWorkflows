"""HMAC signature verification for webhook intake (ticket 35, spec "Triggers").

A webhook Trigger's `hmac` config names the signing secret (the token of a bearer credential in
the same Workspace), the header that carries the signature, and how it is computed and compared.
triggers/webhook.py reads the raw body, loads the secret, and calls `verify_signature` before the
body is parsed and before any Run or idempotency key is recorded.

Schemes:
- generic: the header holds the digest, optionally after `prefix`. With signed_payload "body"
  the message is the raw body. With "timestamp_body" it is "{timestamp}.{body}", where the
  timestamp comes from `timestamp_header`.
- stripe: `Stripe-Signature: t=<ts>,v1=<hex>[,v1=<hex>]`. The message is "{t}.{body}", and any
  v1 that matches is accepted (Stripe sends several during secret rotation).
- slack: `X-Slack-Signature: v0=<hex>` with the timestamp in `timestamp_header`. The message is
  "v0:{timestamp}:{body}".

Freshness. When a timestamp is in play (any scheme with a timestamp), it must be within ±300 s
of app_now(), the database clock. The check runs only after the signature matches, so an
unauthenticated caller learns nothing about the clock from a refusal.

Caveat. Under generic signed_payload "body", a timestamp_header is not covered by the signature,
so it proves nothing about freshness. Use signed_payload "timestamp_body" for replay protection.
"""

import base64
import hashlib
import hmac
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

TIMESTAMP_TOLERANCE = timedelta(seconds=300)
MAX_TIMESTAMP_DIGITS = 12
_HEADER_NAME = r"^[A-Za-z0-9-]+$"
# Slack's signature version prefix. The scheme sets it, so the config may not.
_SCHEME_PREFIX = {"slack": "v0="}


class HmacConfig(BaseModel):
    """The `hmac` part of a webhook Trigger's config. Validated on create and update."""

    model_config = ConfigDict(extra="forbid")

    # The credential whose bearer token is the signing secret.
    credential_id: uuid.UUID
    header: str = Field(min_length=1, max_length=100, pattern=_HEADER_NAME)
    algorithm: Literal["sha256", "sha1"] = "sha256"
    encoding: Literal["hex", "base64"] = "hex"
    prefix: str | None = Field(default=None, min_length=1, max_length=50)
    timestamp_header: str | None = Field(
        default=None, min_length=1, max_length=100, pattern=_HEADER_NAME
    )
    signed_payload: Literal["body", "timestamp_body"] = "body"
    scheme: Literal["generic", "stripe", "slack"] = "generic"

    @model_validator(mode="after")
    def _check_scheme(self) -> Self:
        if self.scheme == "generic":
            if self.signed_payload == "timestamp_body" and self.timestamp_header is None:
                raise ValueError("signed_payload timestamp_body needs a timestamp_header")
            return self
        if self.algorithm != "sha256" or self.encoding != "hex":
            raise ValueError(f"the {self.scheme} scheme uses sha256 and hex")
        if self.prefix is not None or self.signed_payload != "body":
            raise ValueError(f"the {self.scheme} scheme sets its own prefix and signed payload")
        if self.scheme == "stripe" and self.timestamp_header is not None:
            raise ValueError("the stripe scheme reads the timestamp from its own header")
        if self.scheme == "slack" and self.timestamp_header is None:
            raise ValueError("the slack scheme needs a timestamp_header")
        return self


class SignatureRefused(Exception):
    """The delivery failed verification. `code` is `invalid_signature` or `stale_timestamp`."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _invalid() -> SignatureRefused:
    return SignatureRefused("invalid_signature")


def _stripe_parts(value: str) -> tuple[str, list[str]]:
    """The timestamp (`t`) and every `v1` signature in a Stripe-Signature header."""
    timestamp: str | None = None
    signatures: list[str] = []
    for part in value.split(","):
        key, _, field_value = part.strip().partition("=")
        if key == "t" and timestamp is None:
            timestamp = field_value
        elif key == "v1":
            signatures.append(field_value)
    if timestamp is None or not signatures:
        raise _invalid()
    return timestamp, signatures


def _strip_prefix(value: str, prefix: str | None) -> str:
    if prefix is None:
        return value
    if not value.startswith(prefix):
        raise _invalid()
    return value[len(prefix) :]


def _timestamp_seconds(text: str) -> datetime:
    if not text.isdigit() or len(text) > MAX_TIMESTAMP_DIGITS:
        raise _invalid()
    return datetime.fromtimestamp(int(text), tz=UTC)


def _signed_message(config: HmacConfig, timestamp: str | None, raw: bytes) -> bytes:
    if config.scheme == "stripe":
        return f"{timestamp}.".encode() + raw
    if config.scheme == "slack":
        return f"v0:{timestamp}:".encode() + raw
    if config.signed_payload == "timestamp_body":
        return f"{timestamp}.".encode() + raw
    return raw


def _encode(digest: bytes, encoding: str) -> bytes:
    if encoding == "hex":
        return digest.hex().encode()
    return base64.b64encode(digest)


def verify_signature(
    config: HmacConfig,
    secret: str,
    headers: Mapping[str, str],
    raw: bytes,
    now: datetime,
) -> None:
    """Raise SignatureRefused unless the delivery's signature is genuine and, when a timestamp is
    in play, within the tolerance of `now` (the database clock). `headers` keys are lowercase."""
    value = headers.get(config.header.lower(), "")
    if not value:
        raise _invalid()

    timestamp: str | None
    if config.scheme == "stripe":
        timestamp, candidates = _stripe_parts(value)
    else:
        prefix = config.prefix if config.scheme == "generic" else _SCHEME_PREFIX.get(config.scheme)
        candidates = [_strip_prefix(value, prefix)]
        timestamp = None
        if config.timestamp_header is not None:
            timestamp = headers.get(config.timestamp_header.lower(), "")
            if not timestamp:
                raise _invalid()
    if timestamp is None and (config.scheme != "generic" or config.signed_payload != "body"):
        raise _invalid()
    moment = _timestamp_seconds(timestamp) if timestamp is not None else None

    digest = hmac.new(
        secret.encode(),
        _signed_message(config, timestamp, raw),
        getattr(hashlib, config.algorithm),
    ).digest()
    expected = _encode(digest, config.encoding)
    for candidate in candidates:
        # Hex is case-insensitive; base64 is not, so only hex is normalised.
        given = candidate.lower() if config.encoding == "hex" else candidate
        if hmac.compare_digest(given.encode(), expected):
            break
    else:
        raise _invalid()

    if moment is not None and abs(now - moment) > TIMESTAMP_TOLERANCE:
        raise SignatureRefused("stale_timestamp")
