"""IMAP access for the polling Trigger's IMAP source (ticket 08, spec "Triggers").

A poll Trigger with `source: "imap"` reads one mailbox. Each poll is two sessions, both run by
`asyncio.to_thread` as `infra/email.py` runs smtplib:

1. `list_recent_uids`: SELECT the mailbox read-only, SEARCH for the criteria, and report the
   UIDVALIDITY and the highest BASELINE_UIDS UIDs. No message is read.
2. `fetch_messages`: for the UIDs the engine has not seen, FETCH each message with
   `BODY.PEEK[]`, so reading never sets \\Seen. The message is parsed with the standard library's
   `email` package into the trigger payload. Attachments are read from the server but their content
   is not kept.

The network policy is the one outbound HTTP uses. The host is checked with `vet_host` (the same
address rules as `ctx.http`), then the session connects to the checked address, while TLS
verifies the host name the Credential names (SNI and the certificate). The strict policy's
web-port rule does not apply: IMAP uses 993 or 143. Everything else is the same.

Search criteria are one of ALL, UNSEEN, FROM <address>, SUBJECT <text>. The value is checked by
`parse_search` and quoted here; it is never passed to the server raw.

Failures raise ImapError with one of the CODE_* constants. Messages never include the password.
"""

from __future__ import annotations

import asyncio
import contextlib
import email
import email.policy
import email.utils
import imaplib
import re
import socket
import ssl
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from email.message import EmailMessage
from html.parser import HTMLParser
from typing import Any, Literal, cast

from autoworkflows.infra.http import HttpTransportError, SsrfBlocked, SsrfPolicy, vet_host

IMAP_TIMEOUT_S = 30.0
# The highest UIDs a poll considers. A Baseline records them; a later poll starts Runs for the
# unseen ones among them, so at most this many Runs start per poll.
BASELINE_UIDS = 50
TEXT_MAX_CHARS = 20_000
SUBJECT_MAX_CHARS = 200

Security = Literal["none", "starttls", "ssl"]
SearchKind = Literal["ALL", "UNSEEN", "FROM", "SUBJECT"]

CODE_BLOCKED = "imap_blocked"
CODE_AUTH = "imap_auth_failed"
CODE_MAILBOX = "imap_mailbox_missing"
CODE_CONNECTION = "imap_connection"

AUTH_HINT = (
    "the server refused the login; for Gmail use an app password (2-Step Verification must be on)"
)

_ADDRESS = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+")
_PRINTABLE_ASCII = re.compile(r"[\x20-\x7e]+")
_MAILBOX_CHARS = re.compile(r"[\x20-\x7e]{1,255}")


class ImapError(Exception):
    """An IMAP failure. `code` is one of the CODE_* constants; `message` carries no secret."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ImapAccount:
    """What a connection needs, from an `imap` Credential. `password` is secret."""

    host: str
    port: int
    username: str
    password: str
    security: Security


@dataclass(frozen=True)
class ImapSearch:
    """A search criterion. `value` is empty for ALL and UNSEEN."""

    kind: SearchKind
    value: str = ""

    @property
    def text(self) -> str:
        """The canonical stored form, e.g. `FROM billing@example.com`."""
        return self.kind if not self.value else f"{self.kind} {self.value}"

    def criteria(self) -> str:
        """The IMAP SEARCH key, with the value quoted. Only this module builds it."""
        if self.kind == "FROM":
            return f'FROM "{self.value}"'
        if self.kind == "SUBJECT":
            escaped = self.value.replace("\\", "\\\\").replace('"', '\\"')
            return f'SUBJECT "{escaped}"'
        return self.kind


def parse_search(text: str) -> ImapSearch | None:
    """The criterion a stored or submitted search text names, or None when it is not one of the
    four allowed forms. The keyword is case-insensitive; the value is kept as written."""
    keyword, _, value = text.partition(" ")
    kind = keyword.upper()
    if value == "" and kind == "ALL":
        return ImapSearch("ALL")
    if value == "" and kind == "UNSEEN":
        return ImapSearch("UNSEEN")
    if kind == "FROM" and _ADDRESS.fullmatch(value):
        return ImapSearch("FROM", value)
    if kind == "SUBJECT" and len(value) <= SUBJECT_MAX_CHARS and _PRINTABLE_ASCII.fullmatch(value):
        return ImapSearch("SUBJECT", value)
    return None


def valid_mailbox(name: str) -> bool:
    """A mailbox name this module can select: printable ASCII, 1 to 255 characters."""
    return _MAILBOX_CHARS.fullmatch(name) is not None


@dataclass(frozen=True)
class MailboxListing:
    uidvalidity: int
    # Ascending. The highest BASELINE_UIDS UIDs that match the search.
    uids: list[int]


@dataclass(frozen=True)
class ImapMessage:
    uid: int
    uidvalidity: int
    message_id: str
    sender: str
    to: str
    cc: str
    subject: str
    # ISO 8601, or None when the Date header is missing or unreadable.
    date: str | None
    text: str
    has_attachments: bool

    def payload(self) -> dict[str, Any]:
        """The Run's trigger payload (ticket 08)."""
        return {
            "uid": self.uid,
            "uidvalidity": self.uidvalidity,
            "message_id": self.message_id,
            "from": self.sender,
            "to": self.to,
            "cc": self.cc,
            "subject": self.subject,
            "date": self.date,
            "text": self.text,
            "has_attachments": self.has_attachments,
        }


async def list_recent_uids(
    account: ImapAccount, mailbox: str, search: ImapSearch, *, policy: SsrfPolicy
) -> MailboxListing:
    """SELECT the mailbox read-only, SEARCH, and report UIDVALIDITY with the highest UIDs."""
    address = await _vet(account, policy)
    criteria = search.criteria()

    def work(conn: imaplib.IMAP4, uidvalidity: int) -> MailboxListing:
        typ, data = conn.uid("SEARCH", criteria)
        if typ != "OK":
            raise ImapError(CODE_CONNECTION, "the server could not search the mailbox")
        uids = sorted(int(token) for token in (data[0] or b"").split())
        return MailboxListing(uidvalidity=uidvalidity, uids=uids[-BASELINE_UIDS:])

    return await asyncio.to_thread(_run_session, account, address, mailbox, work)


async def fetch_messages(
    account: ImapAccount,
    mailbox: str,
    uids: list[int],
    *,
    uidvalidity: int,
    policy: SsrfPolicy,
) -> list[ImapMessage]:
    """The messages with these UIDs, in the order given. Messages that no longer exist are
    skipped. If the mailbox was renumbered while it was read, nothing is returned: the next poll
    sees the new UIDVALIDITY and takes a Baseline."""
    if not uids:
        return []
    address = await _vet(account, policy)

    def work(conn: imaplib.IMAP4, current: int) -> list[ImapMessage]:
        if current != uidvalidity:
            return []
        messages: list[ImapMessage] = []
        for uid in uids:
            typ, data = conn.uid("FETCH", str(uid), "(UID BODY.PEEK[])")
            raw = _literal(data) if typ == "OK" else None
            if raw is not None:
                messages.append(parse_message(raw, uid=uid, uidvalidity=current))
        return messages

    return await asyncio.to_thread(_run_session, account, address, mailbox, work)


def parse_message(raw: bytes, *, uid: int, uidvalidity: int) -> ImapMessage:
    """One RFC 5322 message into the fields the trigger payload carries. Header values are
    decoded (RFC 2047). The text is the text/plain part, or the text/html part with its tags
    removed, truncated to TEXT_MAX_CHARS."""
    message = cast(EmailMessage, email.message_from_bytes(raw, policy=email.policy.default))
    return ImapMessage(
        uid=uid,
        uidvalidity=uidvalidity,
        message_id=_header(message, "Message-ID"),
        sender=_header(message, "From"),
        to=_header(message, "To"),
        cc=_header(message, "Cc"),
        subject=_header(message, "Subject"),
        date=_date(message),
        text=_text(message),
        has_attachments=any(
            part.get_filename() or part.get_content_disposition() == "attachment"
            for part in message.walk()
            if not part.is_multipart()
        ),
    )


def _header(message: EmailMessage, name: str) -> str:
    value = message.get(name)
    return str(value).strip() if value is not None else ""


def _date(message: EmailMessage) -> str | None:
    raw = message.get("Date")
    if raw is None:
        return None
    try:
        parsed = email.utils.parsedate_to_datetime(str(raw))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _text(message: EmailMessage) -> str:
    part = message.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        content = str(part.get_content())
    except (LookupError, ValueError, KeyError):
        payload = part.get_payload(decode=True)
        content = payload.decode("utf-8", "replace") if isinstance(payload, bytes) else ""
    if part.get_content_type() == "text/html":
        content = _strip_html(content)
    return content[:TEXT_MAX_CHARS]


class _TextOnly(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def _strip_html(markup: str) -> str:
    parser = _TextOnly()
    parser.feed(markup)
    parser.close()
    return " ".join("".join(parser.parts).split())


def _literal(data: list[Any]) -> bytes | None:
    """The message bytes of a `BODY[]` FETCH response, or None when there are none."""
    for item in data:
        if isinstance(item, tuple):
            body = item[1]
            if isinstance(body, bytes):
                return body
    return None


async def _vet(account: ImapAccount, policy: SsrfPolicy) -> str:
    """The guard on the host, before anything connects. Returns the address to connect to."""
    host = account.host.strip().lower()
    try:
        address = await vet_host(host, account.port, policy, standard_ports_only=False)
    except SsrfBlocked as exc:
        raise ImapError(CODE_BLOCKED, f"the IMAP host is not allowed: {exc}") from None
    except HttpTransportError:
        raise ImapError(CODE_CONNECTION, f"could not resolve the IMAP host {host}") from None
    return str(address)


class _PinnedImap(imaplib.IMAP4):
    """An IMAP session to a checked address that still names the host for TLS: the socket goes
    to `address`, and the certificate and SNI are checked against `server_name`."""

    def __init__(
        self, *, address: str, server_name: str, port: int, implicit_tls: bool, timeout: float
    ) -> None:
        self._address = address
        self._implicit_tls = ssl.create_default_context() if implicit_tls else None
        super().__init__(server_name, port, timeout)

    def _create_socket(self, timeout: float | None) -> socket.socket:
        sock = socket.create_connection((self._address, self.port), timeout)
        if self._implicit_tls is not None:
            return self._implicit_tls.wrap_socket(sock, server_hostname=self.host)
        return sock


def _run_session[T](
    account: ImapAccount,
    address: str,
    mailbox: str,
    work: Callable[[imaplib.IMAP4, int], T],
) -> T:
    """Connect, log in, select the mailbox read-only, run `work(conn, uidvalidity)`, log out.
    Runs in a worker thread. Protocol and socket failures become ImapError."""
    host = account.host.strip().lower()
    conn: _PinnedImap | None = None
    try:
        conn = _PinnedImap(
            address=address,
            server_name=host,
            port=account.port,
            implicit_tls=account.security == "ssl",
            timeout=IMAP_TIMEOUT_S,
        )
        if account.security == "starttls":
            conn.starttls(ssl.create_default_context())
        try:
            conn.login(account.username, account.password)
        except imaplib.IMAP4.error:
            raise ImapError(CODE_AUTH, AUTH_HINT) from None
        typ, _ = conn.select(_quoted(mailbox), readonly=True)
        if typ != "OK":
            raise ImapError(CODE_MAILBOX, f"the mailbox {mailbox!r} does not exist")
        _, values = conn.response("UIDVALIDITY")
        if not values or values[0] is None:
            raise ImapError(CODE_CONNECTION, "the server did not report UIDVALIDITY")
        return work(conn, int(values[0]))
    except ImapError:
        raise
    except (imaplib.IMAP4.error, OSError, ValueError):
        raise ImapError(CODE_CONNECTION, f"could not read the mailbox on {host}") from None
    finally:
        if conn is not None:
            with contextlib.suppress(Exception):
                conn.logout()


def _quoted(mailbox: str) -> str:
    return '"' + mailbox.replace("\\", "\\\\").replace('"', '\\"') + '"'
