"""Guarded outbound HTTP (spec "Outbound integrations and protection", ADR-0010).

Two policies. PERMISSIVE_POLICY is the default of a local install: `localhost`, private addresses
and any port are allowed, so a Workflow can call the user's own services. STRICT_POLICY (the
`HTTP_STRICT_NETWORK` setting) is the old SSRF guard: no blocked address range, ports 80 and 443
only. Both apply the URL checks below and resolve and connect as described, so the DNS-rebinding
protection holds in either mode.

Every outbound request a Node makes goes through `GuardedHttpClient`. For each hop it:

1. parses the URL with httpx and refuses credentials, schemes other than http/https, and host
   text that is not a hostname or an IP literal;
2. resolves the host itself (an IP literal is its own only address) and checks every address
   against the policy: under the strict policy one blocked or off-port address rejects the whole
   name, so a mix of public and private records cannot be used to slip through;
3. connects to the first checked address by IP literal, sending the original Host header and,
   for https, the original name as SNI, so TLS verifies the name the caller asked for and no
   second DNS lookup can change the target (no DNS rebinding).

Redirects are followed by hand: at most MAX_REDIRECTS, each hop repeating steps 1 to 3.

Only the test fixtures set `test_allow` (lets a scripted local server through the strict policy)
and `resolver` (injects fake DNS). Production code picks one of the two policies below, and a test
asserts that no source file outside tests/ builds another.

IPv4-mapped IPv6 addresses (`::ffff:a.b.c.d`) are unwrapped and checked as IPv4. Other
IPv6 transition forms (IPv4-compatible `::a.b.c.d`, 6to4 `2002::/16`, Teredo) are not unwrapped:
they are not in the spec's block list and are not treated specially.
"""

import asyncio
import errno as errno_codes
import ipaddress
import re
import socket
import ssl
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

import httpx

MAX_REDIRECTS: Final = 5
MAX_RESPONSE_BYTES: Final = 5 * 1024 * 1024
REDIRECT_STATUSES: Final = frozenset({301, 302, 303, 307, 308})
DEFAULT_PORTS: Final[dict[str, int]] = {"http": 80, "https": 443}
STANDARD_PORTS: Final = frozenset({80, 443})

# Headers the caller may not control: the guard sets Host and Connection itself, and framing
# headers belong to httpx.
_DROPPED_REQUEST_HEADERS: Final = frozenset(
    {"host", "connection", "content-length", "transfer-encoding"}
)
# Credentials are dropped when a redirect leaves the origin that received them.
_CROSS_ORIGIN_DROPPED: Final = frozenset({"authorization", "proxy-authorization", "cookie"})

_HOSTNAME = re.compile(r"[a-z0-9_-]+(\.[a-z0-9_-]+)*\.?")

Resolver = Callable[[str], Awaitable[list[str]]]


@dataclass(frozen=True)
class SsrfPolicy:
    """What the guard lets through. Production uses STRICT_POLICY or PERMISSIVE_POLICY.

    `permissive` skips the blocked address ranges and the port rule. `test_allow` holds (ip, port)
    pairs that are allowed despite the block rules. Only test fixtures set it. `resolver` replaces
    DNS (test fixtures only); it returns the address strings for a name and may raise
    socket.gaierror for an unknown name.
    """

    permissive: bool = False
    test_allow: frozenset[tuple[str, int]] = frozenset()
    resolver: Resolver | None = None


STRICT_POLICY: Final = SsrfPolicy()
PERMISSIVE_POLICY: Final = SsrfPolicy(permissive=True)


def policy_for(strict_network: bool) -> SsrfPolicy:
    """The policy the `HTTP_STRICT_NETWORK` setting selects."""
    return STRICT_POLICY if strict_network else PERMISSIVE_POLICY


def _networks(*texts: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    return tuple(ipaddress.ip_network(text) for text in texts)


_BLOCKED_IPV4 = _networks(
    "0.0.0.0/8",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "127.0.0.0/8",
    "169.254.0.0/16",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "198.18.0.0/15",
    "224.0.0.0/4",
    "240.0.0.0/4",
    "255.255.255.255/32",
)
_BLOCKED_IPV6 = _networks(
    "::1/128",
    "::/128",
    "fc00::/7",
    "fe80::/10",
    "ff00::/8",
    "64:ff9b::/96",
)


def is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True when the address is in one of the blocked ranges. IPv4-mapped IPv6 is unwrapped."""
    if isinstance(ip, ipaddress.IPv6Address):
        mapped = ip.ipv4_mapped
        if mapped is not None:
            return is_blocked_ip(mapped)
        return any(ip in network for network in _BLOCKED_IPV6)
    return any(ip in network for network in _BLOCKED_IPV4)


class SsrfBlocked(Exception):
    """The URL or one of its addresses is not allowed. The message never includes the path."""


class TooManyRedirects(Exception):
    pass


class ResponseTooLarge(Exception):
    pass


class HttpTransportError(Exception):
    """A connection or protocol failure. `kind` is one of the classes in ticket 23."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message


@dataclass(frozen=True)
class HttpResult:
    status: int
    headers: dict[str, str]
    body: bytes
    url: str


@dataclass(frozen=True)
class CheckedTarget:
    """A URL that passed the guard, with the address a connection must use."""

    scheme: str
    host: str
    port: int
    address: ipaddress.IPv4Address | ipaddress.IPv6Address


class _CookielessClient(httpx.AsyncClient):
    """httpx keeps one cookie jar per client, and a worker's client serves every Workspace.
    Cookies must neither be stored nor sent, so the jar is always a throwaway empty one."""

    @property
    def cookies(self) -> httpx.Cookies:
        return httpx.Cookies()

    @cookies.setter
    def cookies(self, value: Any) -> None:
        del value


async def _system_resolve(host: str) -> list[str]:
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [str(info[4][0]) for info in infos]


def _parse(text: str) -> httpx.URL:
    try:
        return httpx.URL(text)
    except httpx.InvalidURL as exc:
        raise SsrfBlocked("the URL is not a valid http or https URL") from exc


def _join(base: httpx.URL, location: str) -> httpx.URL:
    try:
        return base.join(location)
    except httpx.InvalidURL as exc:
        raise SsrfBlocked("a redirect points to an invalid URL") from exc


def _origin(url: httpx.URL) -> tuple[str, str, int]:
    return (url.scheme, url.raw_host.decode("ascii"), url.port or DEFAULT_PORTS.get(url.scheme, 0))


def _flatten_headers(headers: httpx.Headers) -> dict[str, str]:
    merged: dict[str, str] = {}
    for key, value in headers.multi_items():
        name = key.lower()
        merged[name] = f"{merged[name]}, {value}" if name in merged else value
    return merged


def _classify(exc: BaseException) -> str:
    """Best-effort mapping from httpx and its causes to a transport error kind."""
    cause: BaseException | None = exc
    seen = 0
    errnos: set[int] = set()
    cert_failure = False
    while cause is not None and seen < 10:
        if isinstance(cause, ssl.SSLCertVerificationError):
            cert_failure = True
        if isinstance(cause, OSError) and cause.errno is not None:
            errnos.add(cause.errno)
        cause = cause.__cause__ or cause.__context__
        seen += 1
    if cert_failure:
        return "tls_invalid"
    if isinstance(exc, httpx.ConnectTimeout):
        return "connect_timeout"
    if isinstance(exc, httpx.TimeoutException):
        return "read_timeout"
    if errno_codes.ECONNREFUSED in errnos:
        return "connect_refused"
    if errno_codes.ECONNRESET in errnos or isinstance(
        exc, (httpx.ReadError, httpx.WriteError, httpx.RemoteProtocolError)
    ):
        return "connect_reset"
    return "other"


def _transport_error(exc: httpx.HTTPError, host: str) -> HttpTransportError:
    kind = _classify(exc)
    return HttpTransportError(kind, f"{kind} while contacting {host}")


async def vet_host(
    host: str,
    port: int,
    policy: SsrfPolicy,
    *,
    standard_ports_only: bool = True,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Apply the guard to a host and port, for any protocol. Returns the address to connect to.

    This is the check `GuardedHttpClient` runs on every hop, and the IMAP polling source runs it
    too, so both obey one policy. Every resolved address must pass (see the module docstring).
    `standard_ports_only` is the strict policy's port rule (80 and 443 only). The IMAP source
    passes False: its ports (993, 143) are not web ports, but the address rules still apply.
    Raises SsrfBlocked, or HttpTransportError (dns_nxdomain, dns_failure)."""
    literal = _ip_literal(host)
    if literal is None and not _HOSTNAME.fullmatch(host):
        raise SsrfBlocked("the host is not a valid hostname")

    if literal is not None:
        addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = [literal]
    else:
        addresses = await _resolve(host, policy)

    for address in addresses:
        refusal = _refusal(address, port, policy, standard_ports_only=standard_ports_only)
        if refusal is not None:
            if literal is not None:
                raise SsrfBlocked(refusal)
            raise SsrfBlocked(f"{host} resolves to an address that is not allowed")
    return addresses[0]


async def _resolve(
    host: str, policy: SsrfPolicy
) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    resolver = policy.resolver or _system_resolve
    try:
        texts = await resolver(host)
    except socket.gaierror as exc:
        kind = (
            "dns_nxdomain" if exc.errno in (socket.EAI_NONAME, socket.EAI_NODATA) else "dns_failure"
        )
        raise HttpTransportError(kind, f"could not resolve {host}") from exc
    except OSError as exc:
        raise HttpTransportError("dns_failure", f"could not resolve {host}") from exc
    if not texts:
        raise HttpTransportError("dns_nxdomain", f"could not resolve {host}")
    addresses: list[ipaddress.IPv4Address | ipaddress.IPv6Address] = []
    for text in texts:
        parsed = _ip_literal(text)
        if parsed is None:
            raise SsrfBlocked(f"{host} resolves to a value that is not an IP address")
        addresses.append(parsed)
    return addresses


def _refusal(
    address: ipaddress.IPv4Address | ipaddress.IPv6Address,
    port: int,
    policy: SsrfPolicy,
    *,
    standard_ports_only: bool,
) -> str | None:
    """Why this (address, port) may not be connected to, or None when it may."""
    if (str(address), port) in policy.test_allow:
        return None
    if getattr(address, "scope_id", None) is not None:
        return "scoped IPv6 addresses are not allowed"
    if policy.permissive:
        return None
    if is_blocked_ip(address):
        return f"the address {address} is not allowed"
    if standard_ports_only and port not in STANDARD_PORTS:
        return f"the port {port} is not allowed"
    return None


class GuardedHttpClient:
    """One per worker. Thread-unsafe state is none: each call builds its own requests."""

    def __init__(self, policy: SsrfPolicy = STRICT_POLICY) -> None:
        self._policy = policy
        self._client = _CookielessClient(follow_redirects=False, trust_env=False)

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
    ) -> HttpResult:
        """Send one request, following redirects by hand. `timeout_s` bounds the whole call."""
        try:
            async with asyncio.timeout(timeout_s):
                return await self._follow(method, _parse(url), dict(headers), content, timeout_s)
        except TimeoutError as exc:
            raise HttpTransportError("read_timeout", "the request timed out") from exc

    async def _follow(
        self,
        method: str,
        url: httpx.URL,
        headers: dict[str, str],
        content: bytes | None,
        timeout_s: float,
    ) -> HttpResult:
        redirects = 0
        current = url
        while True:
            target = await self._check(current)
            request = self._build_request(method, target, current, headers, content, timeout_s)
            response = await self._send(request, target.host)
            try:
                location = response.headers.get("location")
                if response.status_code in REDIRECT_STATUSES and location is not None:
                    if redirects == MAX_REDIRECTS:
                        raise TooManyRedirects(f"more than {MAX_REDIRECTS} redirects")
                    redirects += 1
                    following = _join(current, location)
                    status = response.status_code
                    if (status == 303 and method != "HEAD") or (
                        status in (301, 302) and method == "POST"
                    ):
                        method = "GET"
                        content = None
                        headers = {k: v for k, v in headers.items() if k.lower() != "content-type"}
                    if _origin(following) != _origin(current):
                        headers = {
                            k: v
                            for k, v in headers.items()
                            if k.lower() not in _CROSS_ORIGIN_DROPPED
                        }
                    current = following
                    continue
                body = await self._read_body(response, target.host)
                return HttpResult(
                    status=response.status_code,
                    headers=_flatten_headers(response.headers),
                    body=body,
                    url=str(current),
                )
            finally:
                await response.aclose()

    async def vet(self, url: str) -> CheckedTarget:
        """Apply the guard to a URL without sending anything. Raises SsrfBlocked or
        HttpTransportError (dns_nxdomain, dns_failure), or returns the address to use."""
        return await self._check(_parse(url))

    async def _check(self, url: httpx.URL) -> CheckedTarget:
        """Apply the guard to one URL. Returns the address the connection must use."""
        if url.userinfo:
            raise SsrfBlocked("URLs with credentials are not allowed")
        scheme = url.scheme
        if scheme not in DEFAULT_PORTS:
            raise SsrfBlocked(f"the scheme {scheme!r} is not allowed")
        host = url.raw_host.decode("ascii")
        port = url.port if url.port is not None else DEFAULT_PORTS[scheme]
        address = await vet_host(host, port, self._policy)
        return CheckedTarget(scheme=scheme, host=host, port=port, address=address)

    def _build_request(
        self,
        method: str,
        target: CheckedTarget,
        url: httpx.URL,
        headers: Mapping[str, str],
        content: bytes | None,
        timeout_s: float,
    ) -> httpx.Request:
        address_text = (
            f"[{target.address}]"
            if isinstance(target.address, ipaddress.IPv6Address)
            else str(target.address)
        )
        path = url.raw_path.decode("ascii")
        connect_url = f"{target.scheme}://{address_text}:{target.port}{path}"

        host_text = f"[{target.host}]" if ":" in target.host else target.host
        default_port = DEFAULT_PORTS[target.scheme]
        host_header = host_text if target.port == default_port else f"{host_text}:{target.port}"
        outgoing = {k: v for k, v in headers.items() if k.lower() not in _DROPPED_REQUEST_HEADERS}
        if not any(k.lower() == "accept-encoding" for k in outgoing):
            # Responses are read as they arrive, so the 5 MB limit counts the bytes that
            # reach us. Compressed bodies would be decoded first, and a decoder can expand a
            # small input into a large chunk.
            outgoing["Accept-Encoding"] = "identity"
        outgoing["Host"] = host_header
        # Connections are never reused: a pooled connection to one IP could otherwise serve a
        # request for another name, whose TLS identity was never verified on it.
        outgoing["Connection"] = "close"
        extensions: dict[str, Any] = {}
        if target.scheme == "https":
            extensions["sni_hostname"] = target.host
        return self._client.build_request(
            method,
            connect_url,
            headers=outgoing,
            content=content,
            timeout=httpx.Timeout(timeout_s),
            extensions=extensions,
        )

    async def _send(self, request: httpx.Request, host: str) -> httpx.Response:
        try:
            return await self._client.send(request, stream=True)
        except httpx.HTTPError as exc:
            raise _transport_error(exc, host) from exc

    async def _read_body(self, response: httpx.Response, host: str) -> bytes:
        declared = response.headers.get("content-length")
        if declared is not None and declared.isdigit() and int(declared) > MAX_RESPONSE_BYTES:
            raise ResponseTooLarge(f"the response from {host} is larger than 5 MB")
        chunks: list[bytes] = []
        total = 0
        try:
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > MAX_RESPONSE_BYTES:
                    raise ResponseTooLarge(f"the response from {host} is larger than 5 MB")
                chunks.append(chunk)
        except httpx.HTTPError as exc:
            raise _transport_error(exc, host) from exc
        return b"".join(chunks)


def _ip_literal(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        parsed = ipaddress.ip_address(text)
    except ValueError:
        return None
    return parsed
