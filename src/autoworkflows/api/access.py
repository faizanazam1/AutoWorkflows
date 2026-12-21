"""Who is signed in, on the hosted preview: Cloudflare Access's signed token (ADR-0017).

Cloudflare Access guards the hosted preview (ADR-0016). After a person signs in, Access adds a
signed JWT in the `Cf-Access-Jwt-Assertion` header to every request it lets through, and the Pages
Function forwards it to Render with the rest of the headers. This module checks that token and
reads the person's email from it. No other header is trusted: `Cf-Access-Authenticated-User-Email`
is plain text that anyone who reaches the service could set.

The check, with the team's settings `AW_ACCESS_TEAM_DOMAIN` and `AW_ACCESS_AUD`:
- signature: RS256, by one of the team's public keys from `https://<team>/cdn-cgi/access/certs`.
  The keys are cached in the process. A token signed by a key id the cache does not hold refetches
  them (Access rotates its keys), at most once every MIN_REFRESH_S seconds.
- issuer `https://<team>`, audience the Access application's AUD tag, and expiry.
- an `email` claim, lower-cased. Service tokens, which have none, are refused.

`AccessIdentityMiddleware` runs the check on every request except `/hooks/` and the health check,
the same paths the proxy gate exempts, and puts the email in the request's state, where
`api/context.py` reads it. It is installed only when both settings are set; locally it does nothing.
"""

import asyncio
import time
from collections.abc import Callable
from typing import Any

import httpx
import jwt
from starlette.types import ASGIApp, Receive, Scope, Send

from autoworkflows.api.problems import problem_response

TOKEN_HEADER = b"cf-access-jwt-assertion"
# The request-state key the middleware sets and api/context.py reads.
EMAIL_STATE_KEY = "access_email"
EXEMPT_PREFIXES = ("/hooks/",)
EXEMPT_PATHS = frozenset({"/api/v1/health"})
ALGORITHMS = ["RS256"]
# Seconds between two key refetches caused by unknown key ids. Bounds the requests a run of
# tokens with made-up key ids can send to the certs endpoint.
MIN_REFRESH_S = 10.0
# Clock difference allowed between Cloudflare and this server when checking exp, nbf and iat.
LEEWAY_S = 10
FETCH_TIMEOUT_S = 5.0


class AccessTokenInvalid(Exception):
    """The token is missing, malformed, badly signed, expired or meant for someone else."""


class AccessKeysUnavailable(Exception):
    """The team's public keys could not be fetched."""


def team_issuer(team_domain: str) -> str:
    """`https://<team>.cloudflareaccess.com`, from the setting with or without a scheme."""
    host = team_domain.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
    return f"https://{host}"


class AccessVerifier:
    """Checks Access tokens for one team and one application. One per process."""

    def __init__(
        self,
        team_domain: str,
        audience: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not team_domain.strip() or not audience.strip():
            raise ValueError("the Access team domain and audience must not be empty")
        self.issuer = team_issuer(team_domain)
        self.certs_url = f"{self.issuer}/cdn-cgi/access/certs"
        self.audience = audience.strip()
        self._transport = transport
        self._clock = clock
        self._keys: dict[str, Any] = {}
        self._fetched_at: float | None = None
        self._lock = asyncio.Lock()

    async def verify(self, token: str) -> str:
        """The token's email, lower-cased. Raises AccessTokenInvalid or AccessKeysUnavailable."""
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AccessTokenInvalid("malformed token") from exc
        kid = header.get("kid")
        if header.get("alg") not in ALGORITHMS or not isinstance(kid, str):
            raise AccessTokenInvalid("unexpected algorithm or no key id")
        key = await self._key(kid)
        try:
            claims = jwt.decode(
                token,
                key=key,
                algorithms=ALGORITHMS,
                audience=self.audience,
                issuer=self.issuer,
                leeway=LEEWAY_S,
                options={"require": ["exp", "iss", "aud"]},
            )
        except jwt.PyJWTError as exc:
            raise AccessTokenInvalid(str(exc)) from exc
        email = claims.get("email")
        if not isinstance(email, str) or not email.strip():
            raise AccessTokenInvalid("the token has no email")
        return email.strip().lower()

    async def _key(self, kid: str) -> Any:
        if kid in self._keys:
            return self._keys[kid]
        async with self._lock:
            # Another request may have refetched while this one waited.
            if kid not in self._keys and self._may_refresh():
                await self._refresh()
        if kid not in self._keys:
            raise AccessTokenInvalid("unknown key id")
        return self._keys[kid]

    def _may_refresh(self) -> bool:
        return self._fetched_at is None or self._clock() - self._fetched_at >= MIN_REFRESH_S

    async def _refresh(self) -> None:
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=FETCH_TIMEOUT_S
            ) as client:
                response = await client.get(self.certs_url)
                response.raise_for_status()
                body = response.json()
            keys: dict[str, Any] = {}
            for jwk in body.get("keys", []):
                if jwk.get("kty") == "RSA" and isinstance(jwk.get("kid"), str):
                    keys[jwk["kid"]] = jwt.PyJWK(jwk, algorithm="RS256").key
        except (httpx.HTTPError, ValueError, AttributeError, jwt.PyJWTError) as exc:
            raise AccessKeysUnavailable(str(exc)) from exc
        self._keys = keys
        self._fetched_at = self._clock()


class AccessIdentityMiddleware:
    """Refuses requests without a valid Access token, and records the email of those with one."""

    def __init__(self, app: ASGIApp, verifier: AccessVerifier) -> None:
        self._app = app
        self._verifier = verifier

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or _is_exempt(scope["path"]):
            await self._app(scope, receive, send)
            return
        token = _header(scope, TOKEN_HEADER)
        status, code, title = 401, "access_token_missing", "Sign in through Cloudflare Access"
        if token:
            try:
                email = await self._verifier.verify(token)
            except AccessTokenInvalid:
                code, title = "access_token_invalid", "The Cloudflare Access token is not valid"
            except AccessKeysUnavailable:
                status, code = 503, "access_keys_unavailable"
                title = "The Cloudflare Access keys could not be fetched; try again"
            else:
                scope.setdefault("state", {})[EMAIL_STATE_KEY] = email
                await self._app(scope, receive, send)
                return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        await problem_response(status, code, title)(scope, receive, send)


def _header(scope: Scope, name: bytes) -> str | None:
    for key, value in scope["headers"]:
        if key == name:
            return value.decode("latin-1")
    return None


def _is_exempt(path: str) -> bool:
    return path in EXEMPT_PATHS or path.startswith(EXEMPT_PREFIXES)
