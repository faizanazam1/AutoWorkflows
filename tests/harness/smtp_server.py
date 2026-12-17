"""A scripted SMTP server for the Email Node tests.

A real listener on 127.0.0.1 speaking just enough SMTP for the standard library's client: EHLO,
optional AUTH PLAIN, MAIL, RCPT, DATA, RSET and QUIT. There is no STARTTLS, so the tests use the
`none` security mode. Every accepted message is recorded. A test can queue replies for the next
messages (`fail_next`) to see how failures are classified.
"""

import asyncio
import base64
import contextlib
import email
import email.policy
from dataclasses import dataclass, field
from email.message import EmailMessage


@dataclass(frozen=True)
class ReceivedMail:
    sender: str
    recipients: tuple[str, ...]
    message: EmailMessage
    login: tuple[str, str] | None


@dataclass
class ScriptedSmtpServer:
    """`credentials` (username, password) turns AUTH on and makes it required."""

    credentials: tuple[str, str] | None = None
    received: list[ReceivedMail] = field(default_factory=list)
    _failures: list[str] = field(default_factory=list)
    _server: asyncio.Server | None = None
    port: int = 0

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def aclose(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    def fail_next(self, *replies: str) -> None:
        """The next messages' DATA command is answered with these replies (for example
        "451 try again later"), one per message, before any message is accepted again."""
        self._failures.extend(replies)

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        async def reply(line: str) -> None:
            writer.write(f"{line}\r\n".encode())
            await writer.drain()

        sender = ""
        recipients: list[str] = []
        login: tuple[str, str] | None = None
        try:
            await reply("220 scripted.test ESMTP")
            while True:
                raw = await reader.readline()
                if not raw:
                    return
                line = raw.decode("utf-8", "replace").rstrip("\r\n")
                verb = line.split(" ", 1)[0].upper()
                if verb in ("EHLO", "HELO"):
                    if self.credentials is not None:
                        await writer.drain()
                        writer.write(b"250-scripted.test\r\n250 AUTH PLAIN\r\n")
                        await writer.drain()
                    else:
                        await reply("250 scripted.test")
                elif verb == "AUTH":
                    parts = line.split(" ")
                    token = parts[2] if len(parts) > 2 else ""
                    _, user, password = base64.b64decode(token).decode().split("\x00")
                    if self.credentials == (user, password):
                        login = (user, password)
                        await reply("235 2.7.0 accepted")
                    else:
                        await reply("535 5.7.8 authentication failed")
                elif verb == "MAIL":
                    if self.credentials is not None and login is None:
                        await reply("530 5.7.0 authentication required")
                        continue
                    sender = line.split(":", 1)[1].strip().strip("<>")
                    recipients = []
                    await reply("250 ok")
                elif verb == "RCPT":
                    recipients.append(line.split(":", 1)[1].strip().strip("<>"))
                    await reply("250 ok")
                elif verb == "DATA":
                    await reply("354 end data with <CR><LF>.<CR><LF>")
                    chunks: list[bytes] = []
                    while True:
                        part = await reader.readline()
                        if part in (b".\r\n", b""):
                            break
                        chunks.append(part[1:] if part.startswith(b"..") else part)
                    if self._failures:
                        await reply(self._failures.pop(0))
                        continue
                    parsed = email.message_from_bytes(b"".join(chunks), policy=email.policy.SMTP)
                    assert isinstance(parsed, EmailMessage)
                    self.received.append(ReceivedMail(sender, tuple(recipients), parsed, login))
                    await reply("250 2.0.0 queued")
                elif verb == "RSET":
                    await reply("250 ok")
                elif verb == "QUIT":
                    await reply("221 bye")
                    return
                else:
                    await reply("502 not implemented")
        finally:
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()
