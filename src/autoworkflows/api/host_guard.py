"""Host-header allowlist: a protection against DNS rebinding.

The app has no login, so it must answer only to the names a local user types: `localhost`,
`127.0.0.1`, `[::1]` and any host named in the AW_ALLOWED_HOSTS setting. A page on another site
can point its own DNS name at 127.0.0.1 and then read the API as "same origin". Its requests
carry that other name in the Host header, so refusing every unknown Host stops it.

`/hooks/` (webhook intake and Wait resume URLs) is exempt: real services and tunnels call those
under whatever name the user exposes them as, and the token in the path is their credential.
"""

from collections.abc import Collection

from starlette.types import ASGIApp, Receive, Scope, Send

from autoworkflows.api.problems import problem_response

EXEMPT_PREFIX = "/hooks/"


def host_name(raw: str) -> str:
    """The lower-case host name of a Host header value, without the port."""
    value = raw.strip().lower()
    if value.startswith("["):
        end = value.find("]")
        return value[: end + 1] if end != -1 else value
    return value.partition(":")[0]


class HostAllowlistMiddleware:
    def __init__(self, app: ASGIApp, allowed_hosts: Collection[str]) -> None:
        self._app = app
        self._allowed = frozenset(host.lower() for host in allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or scope["path"].startswith(EXEMPT_PREFIX):
            await self._app(scope, receive, send)
            return
        host = ""
        for name, value in scope["headers"]:
            if name == b"host":
                host = value.decode("latin-1")
                break
        if host and host_name(host) in self._allowed:
            await self._app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        response = problem_response(
            403,
            "host_not_allowed",
            "This Host is not allowed",
            "Open the app as localhost or 127.0.0.1, or add the name to AW_ALLOWED_HOSTS.",
        )
        await response(scope, receive, send)
