"""Credential encryption: AES-256-GCM, a keyring of versioned keys, and the startup canary.

A credential's secret is encrypted with a fresh 96-bit nonce per encryption, and the AAD is
workspace_id || credential_id (spec "Secrets"). So a ciphertext copied to another row does not
decrypt. The keyring comes from SECRET_KEYS="v2:<base64 32 bytes>,v1:<base64 32 bytes>": the
first key encrypts, and every key decrypts. Keys are parsed strictly, and a bad entry is a
startup error that never echoes the key material.

The canary is one global row encrypted with the keyring. Startup decrypts it (or creates it on a
fresh database). A key set that cannot decrypt it stops the process before it serves.
"""

import base64
import binascii
import os
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.infra.schema import crypto_canary

KEY_BYTES = 32
NONCE_BYTES = 12
CANARY_PLAINTEXT = b"autoworkflows encryption canary v1"
CANARY_AAD = b"canary"
_VERSION = re.compile(r"v[0-9]{1,8}")


class CryptoError(Exception):
    """Base class for encryption failures."""


class KeyringError(CryptoError):
    """SECRET_KEYS is malformed. The message never contains key material."""


class DecryptionError(CryptoError):
    """A ciphertext did not decrypt: unknown key version, wrong AAD, or tampering."""


class CanaryError(CryptoError):
    """The keys cannot decrypt the canary, so the app refuses to start."""


def credential_aad(workspace_id: uuid.UUID, credential_id: uuid.UUID) -> bytes:
    """The additional authenticated data that binds a ciphertext to its row."""
    return workspace_id.bytes + credential_id.bytes


@dataclass(frozen=True)
class Keyring:
    """Versioned AES-256 keys. The first key is the current one (it encrypts)."""

    # repr=False: the key material must never reach a log line or an exception message.
    _keys: Mapping[str, bytes] = field(repr=False)

    @classmethod
    def parse(cls, text: str) -> "Keyring":
        """Parse "vN:<base64>,..." strictly. Raises KeyringError on any defect."""
        if not text.strip():
            raise KeyringError("SECRET_KEYS is empty")
        keys: dict[str, bytes] = {}
        for entry in text.split(","):
            version, separator, encoded = entry.strip().partition(":")
            if not separator or _VERSION.fullmatch(version) is None:
                raise KeyringError("each SECRET_KEYS entry must be vN:<base64>")
            if version in keys:
                raise KeyringError(f"SECRET_KEYS names key version {version} more than once")
            try:
                raw = base64.b64decode(encoded, validate=True)
            except (binascii.Error, ValueError):
                raise KeyringError(f"key {version} is not valid base64") from None
            if len(raw) != KEY_BYTES:
                raise KeyringError(f"key {version} must decode to {KEY_BYTES} bytes")
            keys[version] = raw
        return cls(keys)

    @property
    def current_version(self) -> str:
        return next(iter(self._keys))

    @property
    def versions(self) -> tuple[str, ...]:
        return tuple(self._keys)

    def encrypt(self, plaintext: bytes, aad: bytes) -> tuple[str, bytes, bytes]:
        """Encrypt with the current key and a fresh nonce.

        Returns (key_version, nonce, ciphertext).
        """
        version = self.current_version
        nonce = os.urandom(NONCE_BYTES)
        ciphertext = AESGCM(self._keys[version]).encrypt(nonce, plaintext, aad)
        return version, nonce, ciphertext

    def decrypt(self, key_version: str, nonce: bytes, ciphertext: bytes, aad: bytes) -> bytes:
        """Decrypt with the named key. Raises DecryptionError on any failure."""
        key = self._keys.get(key_version)
        if key is None:
            raise DecryptionError(f"no key with version {key_version!r} is configured")
        if len(nonce) != NONCE_BYTES:
            raise DecryptionError("the nonce has the wrong length")
        try:
            return AESGCM(key).decrypt(nonce, ciphertext, aad)
        except InvalidTag:
            raise DecryptionError("authentication failed") from None


async def verify_canary(engine: AsyncEngine, keyring: Keyring) -> None:
    """Create the canary on a fresh database, then check that the keyring decrypts it.

    The insert is ON CONFLICT DO NOTHING, so two processes starting together agree on one row.
    Raises CanaryError when the row cannot be decrypted or does not hold the expected text.
    """
    version, nonce, ciphertext = keyring.encrypt(CANARY_PLAINTEXT, CANARY_AAD)
    async with engine.begin() as conn:
        await conn.execute(
            pg_insert(crypto_canary)
            .values(
                id=1,
                key_version=version,
                nonce=nonce,
                ciphertext=ciphertext,
            )
            .on_conflict_do_nothing(index_elements=["id"])
        )
        row = (
            await conn.execute(
                select(
                    crypto_canary.c.key_version, crypto_canary.c.nonce, crypto_canary.c.ciphertext
                ).where(crypto_canary.c.id == 1)
            )
        ).one()
    try:
        plaintext = keyring.decrypt(row.key_version, row.nonce, row.ciphertext, CANARY_AAD)
    except DecryptionError as exc:
        raise CanaryError(
            "SECRET_KEYS cannot decrypt the encryption canary; check the keys before starting"
        ) from exc
    if plaintext != CANARY_PLAINTEXT:
        raise CanaryError("the encryption canary holds an unexpected value")
