"""Adapts the SSRF-guarded client (infra) to the SDK's HttpClientPort.

Nodes import only the SDK, so the infra exceptions are translated here into the SDK's
OutboundBlocked and OutboundTransportError.
"""

from collections.abc import Mapping

from autoworkflows.infra.http import (
    GuardedHttpClient,
    HttpTransportError,
    ResponseTooLarge,
    SsrfBlocked,
    TooManyRedirects,
)
from autoworkflows.nodes.sdk import HttpResponse, OutboundBlocked, OutboundTransportError


class OutboundHttp:
    """HttpClientPort over one GuardedHttpClient. Owned by a Worker, which closes it."""

    def __init__(self, client: GuardedHttpClient) -> None:
        self._client = client

    async def aclose(self) -> None:
        await self._client.aclose()

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        content: bytes | None,
        timeout_s: float,
    ) -> HttpResponse:
        try:
            result = await self._client.request(
                method, url, headers=headers, content=content, timeout_s=timeout_s
            )
        except SsrfBlocked as exc:
            raise OutboundBlocked("ssrf_blocked", str(exc)) from exc
        except TooManyRedirects as exc:
            raise OutboundBlocked("too_many_redirects", str(exc)) from exc
        except ResponseTooLarge as exc:
            raise OutboundBlocked("response_too_large", str(exc)) from exc
        except HttpTransportError as exc:
            raise OutboundTransportError(exc.kind, exc.message) from exc
        return HttpResponse(
            status=result.status, headers=result.headers, body=result.body, url=result.url
        )
