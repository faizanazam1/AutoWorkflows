"""Polling Triggers (ticket 54, spec "Triggers", "Idempotency and side effects"; engine-design.md
"Polling").

Config (source "http", the default; a stored config without `source` is http):
    {"request": {"method": "GET", "url": "...", "headers": {}, "query": {}, "credential_id": "..."},
     "items": "<JSONata over the response body>",
     "dedupe_key": "<JSONata over one item: a string or a number>",
     "interval_s": 300}

Config (source "imap", ticket 08): a mailbox read over IMAP, with no items or dedupe_key:
    {"source": "imap", "credential_id": "...", "mailbox": "INBOX", "search": "ALL",
     "interval_s": 300}
`search` is ALL, UNSEEN, FROM <address> or SUBJECT <text>.

`parse_poll_config` checks the shape and the interval; `check_expressions` parses the two
Expressions. Both run on save, so a bad poller cannot be stored. Refusals carry a domain code
(poll_invalid, poll_interval_too_short, expression_invalid) and the config path at fault.

The scheduler tick (`poll_tick`, run by every worker's scheduler loop, ADR-0004) takes due poll
Triggers in the same way cron does: `FOR UPDATE SKIP LOCKED`, then one transaction per Trigger that
enqueues a `poll_trigger` Job (dedupe `poll_trigger:{trigger_id}:{generation}:{due time}`, where
generation counts Baseline resets) and advances
`next_fire_at` past now. Missed polls collapse: the next instant is the first on the interval
grid after now. A Trigger whose Workflow is not runnable is not polled, and its next Baseline is
reset, so enabling the Workflow again does not start Runs for the items that arrived meanwhile.

The Job itself (engine/poll_trigger.py) does the request outside any transaction.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from autoworkflows.infra.expressions import ExpressionError, Expressions
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.imap import ImapSearch, parse_search, valid_mailbox
from autoworkflows.infra.schema import APP_NOW, jobs, triggers
from autoworkflows.triggers.cron import STORED_CONFIG_MIN_INTERVAL_S, workflow_runnable

logger = logging.getLogger("autoworkflows.triggers.poll")

KIND = "poll_trigger"
DEFAULT_METHOD = "GET"
METHODS = ("GET", "POST")
MAX_TRIGGERS_PER_TICK = 50
# The seen-set cap per poll: at most this many Runs start, and the rest wait for the next poll.
MAX_NEW_PER_POLL = 50
MAX_CONSECUTIVE_FAILURES = 10
MAX_KEY_CHARS = 1000

CODE_INVALID = "poll_invalid"
CODE_INTERVAL_TOO_SHORT = "poll_interval_too_short"
CODE_EXPRESSION_INVALID = "expression_invalid"

_CONFIG_FIELDS = frozenset({"request", "items", "dedupe_key", "interval_s"})
_IMAP_FIELDS = frozenset({"source", "credential_id", "mailbox", "search", "interval_s"})
SOURCE_HTTP = "http"
SOURCE_IMAP = "imap"
DEFAULT_MAILBOX = "INBOX"
DEFAULT_SEARCH = "ALL"
_REQUEST_FIELDS = frozenset({"method", "url", "headers", "query", "credential_id"})
_HEADER_NAME_CHARS = frozenset(
    "!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
)


class PollConfigError(Exception):
    """A poll Trigger config is refused. `code` is one of the CODE_* constants; `path` names the
    config member at fault, e.g. `config/request/url`."""

    def __init__(self, code: str, path: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.path = path
        self.message = message


@dataclass(frozen=True)
class PollRequest:
    method: str
    url: str
    headers: dict[str, str]
    query: dict[str, str]
    credential_id: uuid.UUID | None


@dataclass(frozen=True)
class PollConfig:
    request: PollRequest
    items: str
    dedupe_key: str
    interval_s: int

    @property
    def interval(self) -> timedelta:
        return timedelta(seconds=self.interval_s)

    def to_json(self) -> dict[str, Any]:
        """The stored form: only JSON types, every default written out."""
        request: dict[str, Any] = {
            "method": self.request.method,
            "url": self.request.url,
            "headers": dict(self.request.headers),
            "query": dict(self.request.query),
        }
        if self.request.credential_id is not None:
            request["credential_id"] = str(self.request.credential_id)
        return {
            "request": request,
            "items": self.items,
            "dedupe_key": self.dedupe_key,
            "interval_s": self.interval_s,
        }

    def fetch_identity(self) -> dict[str, Any]:
        """What decides the items: a change to it starts a new Baseline."""
        stored = self.to_json()
        return {
            "request": stored["request"],
            "items": stored["items"],
            "dedupe_key": stored["dedupe_key"],
        }


@dataclass(frozen=True)
class ImapPollConfig:
    """The IMAP source (ticket 08): one mailbox, read with a search. Its items are the messages,
    and a message's dedupe key is its UIDVALIDITY and UID, so the config has no Expressions."""

    credential_id: uuid.UUID
    mailbox: str
    search: ImapSearch
    interval_s: int

    @property
    def interval(self) -> timedelta:
        return timedelta(seconds=self.interval_s)

    def to_json(self) -> dict[str, Any]:
        return {
            "source": SOURCE_IMAP,
            "credential_id": str(self.credential_id),
            "mailbox": self.mailbox,
            "search": self.search.text,
            "interval_s": self.interval_s,
        }

    def fetch_identity(self) -> dict[str, Any]:
        """What decides the messages: a change starts a new Baseline. The interval does not."""
        stored = self.to_json()
        return {
            "source": SOURCE_IMAP,
            "credential_id": stored["credential_id"],
            "mailbox": stored["mailbox"],
            "search": stored["search"],
        }


# Either source. Callers branch on the type; the interval and the state fields are common.
AnyPollConfig = PollConfig | ImapPollConfig

# A poll interval is at least a second. (Cron fires at most once a minute by its own syntax.)
MIN_POLL_INTERVAL_S = 1


def parse_poll_config(raw: Mapping[str, Any], *, min_interval_s: int) -> AnyPollConfig:
    """Validate the shape of a poll config and return it normalised, for its source. Raises
    PollConfigError. The interval must be at least `min_interval_s`.

    The Expressions are not parsed here: check_expressions does that for an HTTP source, so the
    scheduler can read a stored config without an Expressions instance."""
    source = raw.get("source", SOURCE_HTTP)
    if source == SOURCE_IMAP:
        return _parse_imap(raw, min_interval_s=min_interval_s)
    if source != SOURCE_HTTP:
        raise PollConfigError(CODE_INVALID, "config/source", "source must be http or imap")
    body = {key: value for key, value in raw.items() if key != "source"}
    unknown = sorted(set(body) - _CONFIG_FIELDS)
    if unknown:
        raise PollConfigError(CODE_INVALID, "config", f"unknown field(s): {', '.join(unknown)}")
    request = _parse_request(body.get("request"))
    items = _non_empty_string(body.get("items"), "config/items")
    dedupe_key = _non_empty_string(body.get("dedupe_key"), "config/dedupe_key")
    interval = _interval(body.get("interval_s"), min_interval_s)
    return PollConfig(request=request, items=items, dedupe_key=dedupe_key, interval_s=interval)


def _parse_imap(raw: Mapping[str, Any], *, min_interval_s: int) -> ImapPollConfig:
    unknown = sorted(set(raw) - _IMAP_FIELDS)
    if unknown:
        raise PollConfigError(CODE_INVALID, "config", f"unknown field(s): {', '.join(unknown)}")
    credential_id = _parse_credential_id(raw.get("credential_id"), "config/credential_id")
    if credential_id is None:
        raise PollConfigError(CODE_INVALID, "config/credential_id", "credential_id is required")
    mailbox = raw.get("mailbox", DEFAULT_MAILBOX)
    if not isinstance(mailbox, str) or not valid_mailbox(mailbox):
        raise PollConfigError(
            CODE_INVALID, "config/mailbox", "mailbox must be 1 to 255 printable ASCII characters"
        )
    search_text = raw.get("search", DEFAULT_SEARCH)
    search = parse_search(search_text) if isinstance(search_text, str) else None
    if search is None:
        raise PollConfigError(
            CODE_INVALID,
            "config/search",
            "search must be ALL, UNSEEN, FROM <address> or SUBJECT <text>",
        )
    interval = _interval(raw.get("interval_s"), min_interval_s)
    return ImapPollConfig(
        credential_id=credential_id, mailbox=mailbox, search=search, interval_s=interval
    )


def _interval(value: Any, min_interval_s: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise PollConfigError(CODE_INVALID, "config/interval_s", "interval_s must be an integer")
    if value < min_interval_s:
        raise PollConfigError(
            CODE_INTERVAL_TOO_SHORT,
            "config/interval_s",
            f"interval_s must be at least {min_interval_s} seconds",
        )
    return value


def check_expressions(config: PollConfig, expressions: Expressions) -> None:
    """Parse the two Expressions. Raises PollConfigError (expression_invalid) with the path."""
    for path, source in (("config/items", config.items), ("config/dedupe_key", config.dedupe_key)):
        try:
            expressions.parse(source)
        except ExpressionError as exc:
            raise PollConfigError(CODE_EXPRESSION_INVALID, path, exc.message) from exc


def _parse_request(raw: Any) -> PollRequest:
    if not isinstance(raw, dict):
        raise PollConfigError(CODE_INVALID, "config/request", "request must be an object")
    typed = dict(raw)
    unknown = sorted(set(typed) - _REQUEST_FIELDS)
    if unknown:
        raise PollConfigError(
            CODE_INVALID, "config/request", f"unknown field(s): {', '.join(unknown)}"
        )
    url = typed.get("url")
    if not isinstance(url, str):
        raise PollConfigError(CODE_INVALID, "config/request/url", "url must be a string")
    _check_url(url)
    method = typed.get("method", DEFAULT_METHOD)
    if method not in METHODS:
        raise PollConfigError(CODE_INVALID, "config/request/method", "method must be GET or POST")
    headers = _string_map(typed.get("headers", {}), "config/request/headers")
    for name in headers:
        if not name or not set(name) <= _HEADER_NAME_CHARS:
            raise PollConfigError(
                CODE_INVALID, "config/request/headers", f"{name!r} is not a header name"
            )
    query = _string_map(typed.get("query", {}), "config/request/query")
    credential_id = _parse_credential_id(typed.get("credential_id"))
    return PollRequest(
        method=method, url=url, headers=headers, query=query, credential_id=credential_id
    )


def _check_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise PollConfigError(
            CODE_INVALID, "config/request/url", "url must be an absolute http or https URL"
        )
    if parts.username is not None or parts.password is not None:
        raise PollConfigError(
            CODE_INVALID,
            "config/request/url",
            "a URL with credentials is not allowed: use a credential instead",
        )


def _non_empty_string(value: Any, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PollConfigError(CODE_INVALID, path, f"{path.rsplit('/', 1)[-1]} must be a string")
    return value


def _string_map(value: Any, path: str) -> dict[str, str]:
    if not isinstance(value, dict) or not all(
        isinstance(key, str) and isinstance(item, str) for key, item in value.items()
    ):
        raise PollConfigError(CODE_INVALID, path, f"{path.rsplit('/', 1)[-1]} must map strings")
    return {str(key): str(item) for key, item in value.items()}


def _parse_credential_id(
    value: Any, path: str = "config/request/credential_id"
) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError as exc:
        raise PollConfigError(CODE_INVALID, path, "credential_id must be a UUID") from exc


# ---- the seen-set key ------------------------------------------------------------------------


def canonical_key(value: Any) -> str:
    """The canonical text of a dedupe key: JSON, so the string "1" and the number 1 differ."""
    return json.dumps(value, separators=(",", ":"), allow_nan=False, ensure_ascii=False)


def key_hash(value: Any) -> str:
    """sha256 of the canonical key, hex. The seen-set and the Run's idempotency key use it."""
    return hashlib.sha256(canonical_key(value).encode("utf-8")).hexdigest()


def run_idempotency_key(trigger_id: uuid.UUID | str, value: Any) -> str:
    return f"poll:{trigger_id}:{key_hash(value)}"


# ---- scheduling ------------------------------------------------------------------------------

_DUE_SQL = (
    select(
        triggers.c.id,
        triggers.c.workspace_id,
        triggers.c.workflow_id,
        triggers.c.config,
        triggers.c.next_fire_at,
        triggers.c.poll_generation,
    )
    .where(
        triggers.c.kind == "poll",
        triggers.c.disabled_at.is_(None),
        triggers.c.next_fire_at <= APP_NOW,
    )
    .order_by(triggers.c.next_fire_at, triggers.c.id)
    .limit(1)
    .with_for_update(skip_locked=True)
)


def next_poll_after(due: datetime, interval: timedelta, now: datetime) -> datetime:
    """The first instant on the grid `due + k * interval` that is after `now`. Missed polls are
    skipped, so a long outage makes one poll, not a burst."""
    steps = (now - due) // interval + 1
    return due + steps * interval


async def poll_tick(engine: AsyncEngine, *, max_triggers: int = MAX_TRIGGERS_PER_TICK) -> int:
    """Enqueue a poll Job for up to `max_triggers` due Triggers, one transaction each. Returns how
    many Triggers were handled."""
    handled = 0
    for _ in range(max_triggers):
        if not await _handle_next_due(engine):
            break
        handled += 1
    return handled


async def _handle_next_due(engine: AsyncEngine) -> bool:
    async with engine.begin() as conn:
        row = (await conn.execute(_DUE_SQL)).mappings().one_or_none()
        if row is None:
            return False
        now = (await conn.execute(text("SELECT app_now()"))).scalar_one()
        try:
            config = parse_poll_config(row["config"], min_interval_s=STORED_CONFIG_MIN_INTERVAL_S)
        except PollConfigError as exc:
            # Unreachable for a Trigger saved through the API. Disabling it keeps one bad row from
            # being selected on every tick.
            logger.error("poll trigger %s has an unusable config (%s); disabled", row["id"], exc)
            await conn.execute(
                text(
                    "UPDATE triggers SET disabled_at = app_now(), disabled_reason = :reason, "
                    "next_fire_at = NULL WHERE id = :id"
                ),
                {"id": row["id"], "reason": "the stored config is unusable"},
            )
            return True

        due = row["next_fire_at"]
        values: dict[str, Any] = {"next_fire_at": next_poll_after(due, config.interval, now)}
        if await workflow_runnable(conn, row["workflow_id"]):
            await _enqueue_poll_job(conn, row, due)
        else:
            # Not polled while off. The next poll after it is runnable again is a Baseline.
            logger.info("poll trigger %s: workflow is not running; no poll", row["id"])
            values["baseline_done"] = False
        await conn.execute(triggers.update().where(triggers.c.id == row["id"]).values(**values))
    return True


async def _enqueue_poll_job(conn: AsyncConnection, row: Any, due: datetime) -> None:
    await conn.execute(
        pg_insert(jobs)
        .values(
            id=new_id(),
            kind=KIND,
            payload={"trigger_id": str(row["id"]), "due_at": due.isoformat()},
            status="queued",
            available_at=APP_NOW,
            attempt=0,
            dedupe_key=f"{KIND}:{row['id']}:{row['poll_generation']}:{due.isoformat()}",
            workspace_id=row["workspace_id"],
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
    )
