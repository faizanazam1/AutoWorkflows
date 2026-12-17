"""A scripted SMTP catcher for the end-to-end tests.

The compose file's mail catcher (Mailpit) needs Docker, so the tests run this instead: a plain SMTP
server on 127.0.0.1 with no TLS and no AUTH. It accepts the commands one send uses (EHLO/HELO,
MAIL, RCPT, DATA, RSET, NOOP, QUIT), stores every message it receives as JSON in the file named by
the first argument, and prints `ready` once it listens.

Usage: python3 -I smtp_catcher.py <messages.json> [port]. Standard library only.
"""

import asyncio
import json
import sys
import time
from pathlib import Path

HOST = "127.0.0.1"


def address(argument: str) -> str:
    """`FROM:<a@b>` or `TO:<a@b>` -> `a@b`."""
    _, _, rest = argument.partition(":")
    return rest.strip().strip("<>")


async def handle(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    store: Path,
    messages: list[dict[str, object]],
) -> None:
    async def reply(line: str) -> None:
        writer.write((line + "\r\n").encode("ascii"))
        await writer.drain()

    sender: str | None = None
    recipients: list[str] = []
    await reply("220 aw-smtp-catcher ready")
    try:
        while True:
            raw = await reader.readline()
            if not raw:
                return
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            verb, _, argument = line.partition(" ")
            verb = verb.upper()
            if verb in ("EHLO", "HELO"):
                sender, recipients = None, []
                await reply("250 aw-smtp-catcher")
            elif verb == "MAIL":
                sender, recipients = address(argument), []
                await reply("250 OK")
            elif verb == "RCPT":
                recipients.append(address(argument))
                await reply("250 OK")
            elif verb == "DATA":
                await reply("354 end data with <CRLF>.<CRLF>")
                body: list[str] = []
                while True:
                    data = await reader.readline()
                    if not data:
                        return
                    text = data.decode("utf-8", "replace").rstrip("\r\n")
                    if text == ".":
                        break
                    body.append(text[1:] if text.startswith("..") else text)
                messages.append(
                    {
                        "from": sender,
                        "to": recipients,
                        "data": "\n".join(body),
                        "received_at": time.time(),
                    }
                )
                store.write_text(json.dumps(messages))
                sender, recipients = None, []
                await reply("250 OK queued")
            elif verb in ("RSET", "NOOP"):
                sender, recipients = (None, []) if verb == "RSET" else (sender, recipients)
                await reply("250 OK")
            elif verb == "QUIT":
                await reply("221 bye")
                return
            else:
                await reply("502 command not implemented")
    finally:
        writer.close()


async def main() -> None:
    store = Path(sys.argv[1])
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 1025
    messages: list[dict[str, object]] = []
    store.write_text("[]")

    async def client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await handle(reader, writer, store, messages)

    server = await asyncio.start_server(client, HOST, port)
    print("ready", flush=True)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
