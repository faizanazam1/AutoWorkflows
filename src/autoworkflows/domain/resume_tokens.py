"""Resume tokens for Wait Steps (ticket 49, spec "Durable waits": a one-time Resume token, 32
random bytes, stored hashed).

Pure: the engine generates the token and stores only its sha256 hex digest. The intake endpoint
hashes the token it is given and looks the digest up. The raw token exists only in memory and in
the resume URL the engine seals for expression data.
"""

import hashlib
import secrets

RESUME_TOKEN_BYTES = 32


def new_resume_token() -> str:
    """32 random bytes, base64url, no padding (43 characters)."""
    return secrets.token_urlsafe(RESUME_TOKEN_BYTES)


def resume_token_hash(token: str) -> str:
    """The stored form of a token: sha256, hex. The lookup key of the resume endpoint."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
