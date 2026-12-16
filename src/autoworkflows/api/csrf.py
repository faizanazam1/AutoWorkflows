"""CSRF guard: mutating /api/ requests must send a non-empty X-Requested-With header.

There is no login, so the app has no cookie for a cross-site request to ride on. The header still
matters: a web page cannot send a custom header to another origin without a CORS preflight, and
the API answers no preflight (it sends no CORS headers), so a page open in the user's browser
cannot drive the local app. /hooks/ paths are not under /api/ and are exempt.
"""

from starlette.types import ASGIApp, Receive, Scope, Send

from autoworkflows.api.problems import problem_response

MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
PROTECTED_PREFIX = "/api/"
REQUIRED_HEADER = b"x-requested-with"


class CsrfHeaderMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _needs_header(scope) or _has_header(scope):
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
