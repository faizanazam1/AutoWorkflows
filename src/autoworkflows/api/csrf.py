"""CSRF guard: mutating /api/ requests must send a non-empty X-Requested-With header.

A cross-site form post cannot set a custom header, so requiring one blocks it. SameSite=Lax
on the session cookie is the second layer. /hooks/ paths are not under /api/ and are exempt.

Requests with an `Authorization: Bearer` header are exempt. A browser never attaches that header
on its own, so there is no ambient credential for a cross-site request to ride on. Auth ignores
the session cookie whenever that header is present (see api/context.py).
"""

from starlette.types import ASGIApp, Receive, Scope, Send

from autoworkflows.api.problems import problem_response

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
PROTECTED_PREFIX = "/api/"
REQUIRED_HEADER = b"x-requested-with"
AUTHORIZATION_HEADER = b"authorization"
BEARER_SCHEME = b"bearer "


class CsrfHeaderMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _needs_header(scope):
            await self._app(scope, receive, send)
            return
        if _has_header(scope) or _has_bearer(scope):
            await self._app(scope, receive, send)
            return
        response = problem_response(
            403,
            "csrf_header_missing",
            "The X-Requested-With header is required on this request",
        )
        await response(scope, receive, send)


def _needs_header(scope: Scope) -> bool:
    return scope["method"] in MUTATING_METHODS and scope["path"].startswith(PROTECTED_PREFIX)


def _has_header(scope: Scope) -> bool:
    for name, value in scope["headers"]:
        if name == REQUIRED_HEADER:
            return value.strip() != b""
    return False


def _has_bearer(scope: Scope) -> bool:
    for name, value in scope["headers"]:
        if name == AUTHORIZATION_HEADER and value.lower().startswith(BEARER_SCHEME):
            return True
    return False
