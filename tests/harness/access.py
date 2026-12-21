"""A stand-in for Cloudflare Access: locally generated RSA keys, a stubbed certs endpoint, and
signed tokens like the ones Access adds in the Cf-Access-Jwt-Assertion header.

`AccessKeys.transport` serves `https://<TEAM_DOMAIN>/cdn-cgi/access/certs` from memory, so an
`AccessVerifier` built with it never leaves the process. `rotate()` adds a new signing key, as
Access does when it rotates.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

from autoworkflows.api.access import AccessVerifier

TEAM_DOMAIN = "test-team.cloudflareaccess.com"
ISSUER = f"https://{TEAM_DOMAIN}"
AUDIENCE = "c0ffee00aud0test0application0tag"
CERTS_URL = f"{ISSUER}/cdn-cgi/access/certs"
TOKEN_HEADER = "Cf-Access-Jwt-Assertion"


class FakeClock:
    """A monotonic clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class AccessKeys:
    def __init__(self) -> None:
        self._keys: dict[str, rsa.RSAPrivateKey] = {}
        self.published: list[str] = []
        self.fetches = 0
        self.failing = False
        self.kid = self.rotate()

    def rotate(self) -> str:
        """Add a new key, publish it, and sign with it from now on. Returns its key id."""
        kid = uuid.uuid4().hex
        self._keys[kid] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.published.append(kid)
        self.kid = kid
        return kid

    def unpublished_key(self) -> str:
        """A key that signs tokens but is not on the certs endpoint."""
        kid = uuid.uuid4().hex
        self._keys[kid] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        return kid

    def certs(self) -> dict[str, Any]:
        keys = []
        for kid in self.published:
            jwk = json.loads(RSAAlgorithm.to_jwk(self._keys[kid].public_key()))
            keys.append({**jwk, "kid": kid, "alg": "RS256", "use": "sig"})
        return {"keys": keys, "public_cert": {}, "public_certs": []}

    def _handle(self, request: httpx.Request) -> httpx.Response:
        if str(request.url) != CERTS_URL:
            return httpx.Response(404)
        self.fetches += 1
        if self.failing:
            return httpx.Response(503)
        return httpx.Response(200, json=self.certs())

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def verifier(self, clock: FakeClock | None = None) -> AccessVerifier:
        if clock is None:
            return AccessVerifier(TEAM_DOMAIN, AUDIENCE, transport=self.transport)
        return AccessVerifier(TEAM_DOMAIN, AUDIENCE, transport=self.transport, clock=clock)

    def token(
        self,
        email: str | None = "ada@example.com",
        *,
        kid: str | None = None,
        header_kid: str | None = None,
        **claims: Any,
    ) -> str:
        """A token as Access issues it, signed by `kid` (the current key by default) and naming
        `header_kid` (the signing key by default) in its header. `claims` override or add claims;
        a value of None drops the claim."""
        now = int(time.time())
        body: dict[str, Any] = {
            "aud": [AUDIENCE],
            "email": email,
            "exp": now + 3600,
            "iat": now,
            "nbf": now,
            "iss": ISSUER,
            "type": "app",
            "identity_nonce": "nonce",
            "sub": str(uuid.uuid4()),
            "country": "GB",
        }
        body.update(claims)
        body = {key: value for key, value in body.items() if value is not None}
        signing_kid = kid or self.kid
        return jwt.encode(
            body,
            self._keys[signing_kid],
            algorithm="RS256",
            headers={"kid": header_kid or signing_kid},
        )
