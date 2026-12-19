"""Proxy gate: on the hosted preview, only requests forwarded by the Pages Function get through.

The app has no login (ADR-0012). On the hosted preview (ADR-0016) Cloudflare Access protects the
Pages site, and the Pages Function forwards `/api` and `/hooks` to the Render service, adding the
shared secret in the X-AW-Proxy-Secret header. The Render service also has its own public
`*.onrender.com` address that Access does not cover, so this middleware refuses any request
without the secret. It is installed only when AW_PROXY_SECRET is set; locally it does nothing.

Exempt: `/hooks/` (webhook intake and Wait resume URLs carry their own token, and Access lets them
through so other services can call them) and the health check, which Render calls directly.
"""

import hmac

from starlette.types import ASGIApp, Receive, Scope, Send

from autoworkflows.api.problems import problem_response

SECRET_HEADER = b"x-aw-proxy-secret"
EXEMPT_PREFIXES = ("/hooks/",)
EXEMPT_PATHS = frozenset({"/api/v1/health"})


class ProxySecretMiddleware:
    def __init__(self, app: ASGIApp, secret: str) -> None:
        if not secret:
            raise ValueError("the proxy secret must not be empty")
        self._app = app
        self._secret = secret.encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or _is_exempt(scope["path"]):
            await self._app(scope, receive, send)
            return
        if self._has_secret(scope):
            await self._app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        response = problem_response(
            403,
            "proxy_secret_missing",
            "Open the app through its Cloudflare Pages address",
        )
        await response(scope, receive, send)

    def _has_secret(self, scope: Scope) -> bool:
        for name, value in scope["headers"]:
            if name == SECRET_HEADER:
                return hmac.compare_digest(value, self._secret)
        return False


def _is_exempt(path: str) -> bool:
    return path in EXEMPT_PATHS or path.startswith(EXEMPT_PREFIXES)
