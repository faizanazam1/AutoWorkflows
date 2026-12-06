"""A scripted external HTTP server and the SSRF test policy that lets it through.

The server is a real HTTP/1.1 listener on 127.0.0.1, so the guard connects to it for real.
Each test queues the replies it wants per path. A path with one queued reply keeps answering
with it; a path with several answers them in order. Every request is recorded, including the
ones that get no reply, so tests can assert what was (and was not) sent.

`FakeResolver` stands in for DNS: the scripted server's name maps to loopback, and the names
below cover each block class. Unknown names are NXDOMAIN, as real DNS would answer.
"""

import asyncio
import contextlib
import datetime
import json
import socket
import ssl
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from autoworkflows.infra.http import SsrfPolicy

SCRIPTED_HOST = "api.scripted.test"
CHUNK_BYTES = 64 * 1024

# Names the tests use. Each maps to the addresses a real resolver would return.
FAKE_DNS: Mapping[str, list[str]] = {
    SCRIPTED_HOST: ["127.0.0.1"],
    "public.test": ["93.184.216.34"],
    "metadata.test": ["169.254.169.254"],
    "private.test": ["10.0.0.5"],
    "mixed.test": ["93.184.216.34", "10.0.0.1"],
    "mapped-private.test": ["::ffff:10.0.0.5"],
}
# Names whose lookup fails on the DNS server side (SERVFAIL, a timeout): not NXDOMAIN.
FAKE_DNS_FAILURES: Mapping[str, int] = {"unstable.test": socket.EAI_AGAIN}


@dataclass(frozen=True)
class Reply:
    status: int = 200
    headers: Mapping[str, str] = field(default_factory=dict)
    body: bytes = b""
    delay_s: float = 0.0
    drop_connection: bool = False
    # Send the body with Transfer-Encoding: chunked, so the client must count bytes as they arrive.
    chunked: bool = False

    @classmethod
    def text(cls, text: str, status: int = 200) -> "Reply":
        return cls(status=status, headers={"Content-Type": "text/plain"}, body=text.encode())

    @classmethod
    def json(cls, value: Any, status: int = 200) -> "Reply":
        return cls(
            status=status,
            headers={"Content-Type": "application/json"},
            body=json.dumps(value).encode(),
        )

    @classmethod
    def redirect(cls, location: str, status: int = 302) -> "Reply":
        return cls(status=status, headers={"Location": location})

    @classmethod
    def drop(cls) -> "Reply":
        """Close the connection without sending a response."""
        return cls(drop_connection=True)


@dataclass(frozen=True)
class RecordedRequest:
    method: str
    target: str  # origin-form request target: path and query
    headers: Mapping[str, str]  # lowercased names
    body: bytes

    @property
    def path(self) -> str:
        return urlsplit(self.target).path


class FakeResolver:
    """A DNS stand-in. Records each name it is asked for, so tests can see what was resolved."""

    def __init__(
        self,
        records: Mapping[str, list[str]] = FAKE_DNS,
        failures: Mapping[str, int] = FAKE_DNS_FAILURES,
    ) -> None:
        self._records = dict(records)
        self._failures = dict(failures)
        self.lookups: list[str] = []

    async def __call__(self, host: str) -> list[str]:
        self.lookups.append(host)
        if host in self._failures:
            raise socket.gaierror(self._failures[host], f"lookup failed: {host}")
        if host not in self._records:
            raise socket.gaierror(socket.EAI_NONAME, f"no such host: {host}")
        return list(self._records[host])


_TLS_CERT: tuple[Path, Path] | None = None


def _self_signed_pair() -> tuple[Path, Path]:
    """A self-signed certificate for the scripted name, written once per test process. httpx
    does not trust it, so a client that verifies it fails with a certificate error."""
    global _TLS_CERT
    if _TLS_CERT is None:
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, SCRIPTED_HOST)])
        now = datetime.datetime.now(datetime.UTC)
        cert = (
            x509.CertificateBuilder()
            .subject_name(name)
            .issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(SCRIPTED_HOST)]), False)
            .sign(key, hashes.SHA256())
        )
        directory = Path(tempfile.mkdtemp(prefix="scripted-tls-"))
        cert_path = directory / "cert.pem"
        key_path = directory / "key.pem"
        cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        key_path.write_bytes(
            key.private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8,
                serialization.NoEncryption(),
            )
        )
        _TLS_CERT = (cert_path, key_path)
    return _TLS_CERT


class ScriptedHttpServer:
    def __init__(self) -> None:
        self.port = 0
        # An HTTPS listener with a certificate no client trusts (see _self_signed_pair).
        self.tls_port = 0
        # A bound port that nobody listens on: connecting to it is refused by the kernel.
        self.refused_port = 0
        self._refused: socket.socket | None = None
        self._queues: dict[str, list[Reply]] = {}
        self._requests: list[RecordedRequest] = []
        self._echo: set[str] = set()
        self._server: asyncio.Server | None = None
        self._tls_server: asyncio.Server | None = None
        self._connections: set[asyncio.Task[None]] = set()

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        self.port = int(self._server.sockets[0].getsockname()[1])
        cert_path, key_path = _self_signed_pair()
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert_path, key_path)
        self._tls_server = await asyncio.start_server(self._accept, "127.0.0.1", 0, ssl=context)
        self.tls_port = int(self._tls_server.sockets[0].getsockname()[1])
        self._refused = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._refused.bind(("127.0.0.1", 0))
        self.refused_port = int(self._refused.getsockname()[1])

    async def aclose(self) -> None:
        if self._refused is not None:
            self._refused.close()
            self._refused = None
        for server in (self._server, self._tls_server):
            if server is not None:
                server.close()
                await server.wait_closed()
        for task in list(self._connections):
            task.cancel()
        if self._connections:
            await asyncio.gather(*self._connections, return_exceptions=True)

    def script(self, path: str, *replies: Reply) -> None:
        """Queue the replies for `path` (with its query, if any). Replaces earlier replies."""
        if not replies:
            raise ValueError("script needs at least one reply")
        self._queues[path] = list(replies)

    def echo(self, path: str) -> None:
        """Answer every request to `path` with a JSON body of its method, target and headers
        (lowercased names), so a test sees exactly what the client sent."""
        self._echo.add(path)

    def requests(self, path: str | None = None) -> list[RecordedRequest]:
        """Recorded requests in arrival order. `path` matches the path without the query."""
        if path is None:
            return list(self._requests)
        return [request for request in self._requests if request.path == path]

    def url(self, path: str) -> str:
        return f"http://{SCRIPTED_HOST}:{self.port}{path}"

    def tls_url(self, path: str) -> str:
        return f"https://{SCRIPTED_HOST}:{self.tls_port}{path}"

    def refused_url(self, path: str = "/") -> str:
        return f"http://{SCRIPTED_HOST}:{self.refused_port}{path}"

    def _next_reply(self, target: str) -> Reply:
        path = urlsplit(target).path
        queue = self._queues.get(target) or self._queues.get(path)
        if not queue:
            return Reply.text("not scripted", status=404)
        if len(queue) == 1:
            return queue[0]
        return queue.pop(0)

    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._connections.add(task)
        try:
            await self._serve(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()
            if task is not None:
                self._connections.discard(task)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        request_line = await reader.readline()
        if not request_line:
            return
        method, target, _version = request_line.decode("latin-1").rstrip("\r\n").split(" ", 2)
        headers: dict[str, str] = {}
        while True:
            line = await reader.readline()
            if line in (b"", b"\r\n", b"\n"):
                break
            name, _, value = line.decode("latin-1").partition(":")
            headers[name.strip().lower()] = value.strip()
        length = int(headers.get("content-length", "0") or "0")
        body = await reader.readexactly(length) if length else b""
        self._requests.append(
            RecordedRequest(method=method, target=target, headers=headers, body=body)
        )

        if urlsplit(target).path in self._echo:
            reply = Reply.json({"method": method, "target": target, "headers": headers})
        else:
            reply = self._next_reply(target)
        if reply.delay_s:
            await asyncio.sleep(reply.delay_s)
        if reply.drop_connection:
            writer.transport.abort()
            return
        try:
            phrase = HTTPStatus(reply.status).phrase
        except ValueError:
            phrase = "Status"
        head = [f"HTTP/1.1 {reply.status} {phrase}"]
        for name, value in reply.headers.items():
            head.append(f"{name}: {value}")
        head.append("Connection: close")
        if reply.chunked:
            head.append("Transfer-Encoding: chunked")
            writer.write(("\r\n".join(head) + "\r\n\r\n").encode("latin-1"))
            for start in range(0, len(reply.body), CHUNK_BYTES):
                piece = reply.body[start : start + CHUNK_BYTES]
                writer.write(f"{len(piece):x}\r\n".encode("latin-1") + piece + b"\r\n")
            writer.write(b"0\r\n\r\n")
        else:
            head.append(f"Content-Length: {len(reply.body)}")
            writer.write(("\r\n".join(head) + "\r\n\r\n").encode("latin-1") + reply.body)
        await writer.drain()


def scripted_policy(server: ScriptedHttpServer, resolver: FakeResolver) -> SsrfPolicy:
    """The only policy a test may use: the scripted server's loopback ports are allowed (plain,
    TLS and the refused one), and DNS is the fake. Everything else is the strict guard."""
    return SsrfPolicy(
        test_allow=frozenset(
            {
                ("127.0.0.1", server.port),
                ("127.0.0.1", server.tls_port),
                ("127.0.0.1", server.refused_port),
            }
        ),
        resolver=resolver,
    )
