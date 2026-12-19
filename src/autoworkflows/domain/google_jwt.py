"""Google service-account keys and their JWT assertions (ticket 07, spec "Secrets").

A google_service_account Credential holds the JSON key file Google issues for a service account.
To call a Google API, the engine trades a signed JWT assertion for an access token at the key's
token_uri (RFC 7523, the jwt-bearer grant). This module does the pure part: it reads the key and
builds and signs the assertion with RS256, through `cryptography`. It does no I/O and reads no
clock: the caller passes `now` (epoch seconds, taken from the database clock, ADR-0008).

The token exchange itself is in engine/credentials.py, behind CredentialsPort.access_token.
"""

import base64
import json
from dataclasses import dataclass
from typing import Any, cast

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

GRANT_TYPE = "urn:ietf:params:oauth:grant-type:jwt-bearer"
# Google's longest accepted assertion lifetime. A token lasts about the same time.
ASSERTION_LIFETIME_S = 3600
_REQUIRED_FIELDS = ("client_email", "private_key", "token_uri")


class ServiceAccountKeyError(ValueError):
    """The key JSON is not a usable service account key. `code` is safe to show; the message
    names the field and never repeats a value."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ServiceAccountKey:
    client_email: str
    private_key: str  # PEM, as Google issues it
    token_uri: str


def load_rsa_private_key(pem: str) -> RSAPrivateKey:
    """The RSA private key of a PEM string. Raises ValueError when it is not one."""
    try:
        key = serialization.load_pem_private_key(pem.encode("utf-8"), password=None)
    except (TypeError, UnsupportedAlgorithm) as exc:
        raise ValueError("not an unencrypted PEM private key") from exc
    if not isinstance(key, RSAPrivateKey):
        raise ValueError("not an RSA private key")
    return key


def parse_service_account_key(raw: str) -> ServiceAccountKey:
    """Read the JSON key file. Only its shape and private key are checked here; the token_uri
    allow-list is a Credential rule (domain/credentials.py)."""
    try:
        value: Any = json.loads(raw)
    except ValueError:
        raise ServiceAccountKeyError("key_json_invalid", "the key is not valid JSON") from None
    if not isinstance(value, dict):
        raise ServiceAccountKeyError("key_json_invalid", "the key must be a JSON object")
    fields = cast(dict[str, Any], value)
    if fields.get("type") != "service_account":
        raise ServiceAccountKeyError(
            "key_json_invalid",
            "the JSON is not a service account key (type must be service_account)",
        )
    for name in _REQUIRED_FIELDS:
        field = fields.get(name)
        if not isinstance(field, str) or field == "":
            raise ServiceAccountKeyError("key_json_invalid", f"the key has no {name}")
    try:
        load_rsa_private_key(fields["private_key"])
    except ValueError:
        raise ServiceAccountKeyError(
            "key_json_invalid", "private_key is not an RSA private key in PEM form"
        ) from None
    return ServiceAccountKey(
        client_email=fields["client_email"],
        private_key=fields["private_key"],
        token_uri=fields["token_uri"],
    )


def build_assertion(key: ServiceAccountKey, *, scopes: str, now: int) -> str:
    """The signed JWT (RS256) that asks Google for an access token for `scopes`.

    `now` is the issue time in epoch seconds. The assertion is valid for ASSERTION_LIFETIME_S."""
    header = {"alg": "RS256", "typ": "JWT"}
    claims = {
        "iss": key.client_email,
        "scope": scopes,
        "aud": key.token_uri,
        "iat": now,
        "exp": now + ASSERTION_LIFETIME_S,
    }
    signing_input = f"{_b64(_json(header))}.{_b64(_json(claims))}"
    signature = load_rsa_private_key(key.private_key).sign(
        signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256()
    )
    return f"{signing_input}.{_b64(signature)}"


def _json(value: dict[str, Any]) -> bytes:
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
