"""Secrets for auth: opaque tokens (stored as sha256 only) and argon2id password hashes.

Password hashing and verification are CPU heavy, so they run in a worker thread.
"""

import asyncio
import hashlib
import secrets
from functools import lru_cache

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError


def new_raw_token() -> str:
    """A URL-safe opaque token. Only its hash is stored."""
    return secrets.token_urlsafe(32)


def hash_token(raw: str) -> bytes:
    """The sha256 digest stored in sessions.token_hash and email_tokens.token_hash."""
    return hashlib.sha256(raw.encode("utf-8")).digest()


@lru_cache(maxsize=1)
def _hasher() -> PasswordHasher:
    # argon2-cffi defaults to argon2id.
    return PasswordHasher()


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher().hash, password)


async def verify_password(password_hash: str | None, password: str) -> bool:
    """False for a missing or malformed hash, so the caller can use one code path for all."""
    if password_hash is None:
        return False
    try:
        return await asyncio.to_thread(_hasher().verify, password_hash, password)
    except (VerificationError, InvalidHashError):
        return False
