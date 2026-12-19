"""The `poll_trigger` Job: one poll of a polling Trigger (ticket 54, spec "Triggers";
engine-design.md "Polling"; ticket 08 for the IMAP source).

The scheduler enqueues it (triggers/poll.py). It runs in three parts:
  1. Read the Trigger and its config, then read the source outside any transaction. An HTTP source
     makes the request through the SSRF-guarded client, with its credential bound by the HTTP
     Node's own code (nodes/http.py), then evaluates the items and their dedupe keys. An IMAP
     source lists the mailbox's newest UIDs (infra/imap.py) and reads the messages it has not seen.
  2. Lock the Trigger row. If it was disabled, or its config changed while the read ran, the
     result is dropped: it was made for a config that no longer applies.
  3. Record the outcome in one transaction. A failure counts toward the 10-failure disable. A
     Baseline records every key and starts nothing. Otherwise each new key is inserted into the
     seen-set, and its Run is created in a savepoint with it: a refusal rolls both back, so the
     key is picked up by a later poll.

A poll that cannot read its source (an HTTP error status, a refused URL, an Expression error,
items that are not an array, a key that is not a string or number, an IMAP login or mailbox
failure) is a failed poll, not a failed Job. The Job completes, so its attempts are not spent on it.

The IMAP source's keys are "<UIDVALIDITY>:<UID>". The mailbox's UIDVALIDITY is kept in
`triggers.poll_state`; when it changes the server has renumbered the mailbox, so the poll is a new
Baseline rather than a Run for every message.
"""

import logging
import math
import uuid
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import urlencode, urlsplit, urlunsplit

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.engine.credentials import EngineCredentials
from autoworkflows.engine.jobs import JobContext
from autoworkflows.engine.redaction import Redactor
from autoworkflows.infra.expressions import ExpressionError
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.imap import (
    ImapAccount,
    ImapError,
    Security,
    fetch_messages,
    list_recent_uids,
)
from autoworkflows.infra.schema import APP_NOW, poll_seen_keys, triggers
from autoworkflows.nodes.http import bind_credential, parse_body
from autoworkflows.nodes.sdk import (
    CredentialUnreadable,
    Fail,
    MissingCredential,
    OutboundBlocked,
    OutboundTransportError,
)
from autoworkflows.runs import ConcurrencyLimitReached, RunCreationError, create_run
from autoworkflows.triggers.cron import STORED_CONFIG_MIN_INTERVAL_S, workflow_runnable
from autoworkflows.triggers.poll import (
    KIND,
    MAX_CONSECUTIVE_FAILURES,
    MAX_KEY_CHARS,
    MAX_NEW_PER_POLL,
    AnyPollConfig,
    ImapPollConfig,
    PollConfig,
    PollConfigError,
    key_hash,
    parse_poll_config,
    run_idempotency_key,
)

logger = logging.getLogger("autoworkflows.engine.poll_trigger")

__all__ = ["KIND", "poll_trigger"]

POLL_TIMEOUT_S = 30.0
# Refusals that stop the Runs of this poll. The keys not yet started are picked up by a later poll.
_REFUSALS = (ConcurrencyLimitReached, RunCreationError)
_IMAP_SECURITY: tuple[str, ...] = ("none", "starttls", "ssl")


@dataclass(frozen=True)
class _Failure:
    code: str
    message: str


@dataclass(frozen=True)
class _Candidate:
    """One distinct item of a poll. `key` is the raw dedupe key, which is hashed. `payload` is the
    Run's trigger payload, scrubbed. It is None for a candidate of a Baseline, which starts no
    Run."""

    key: Any
    hash: str
    payload: Any


@dataclass(frozen=True)
class _Fetched:
    """What a poll read. `state` is what the Trigger keeps in poll_state (the IMAP source's
    UIDVALIDITY), or None. `has_payloads` is False when the read was a Baseline's, which does not
    read messages; such a read cannot start Runs."""

    candidates: list[_Candidate]
    state: dict[str, Any] | None = None
    has_payloads: bool = True


async def poll_trigger(ctx: JobContext) -> None:
    trigger_id = uuid.UUID(ctx.payload["trigger_id"])
    snapshot = await _read_trigger(ctx, trigger_id)
    if snapshot is None:
        return
    try:
        config = parse_poll_config(snapshot["config"], min_interval_s=STORED_CONFIG_MIN_INTERVAL_S)
    except PollConfigError as exc:
        logger.error("poll trigger %s has an unusable config (%s); not polled", trigger_id, exc)
        return

    outcome = await _fetch_any(ctx, trigger_id, snapshot, config)

    async with ctx.engine.begin() as conn:
        locked = (
            (
                await conn.execute(
                    select(
                        triggers.c.config,
                        triggers.c.workflow_id,
                        triggers.c.baseline_done,
                        triggers.c.poll_state,
                        triggers.c.consecutive_failures,
                        triggers.c.disabled_at,
                    )
                    .where(triggers.c.id == trigger_id)
                    .with_for_update()
                )
            )
            .mappings()
            .one_or_none()
        )
        if locked is None or locked["disabled_at"] is not None:
            return
        if locked["config"] != snapshot["config"]:
            logger.info("poll of trigger %s dropped: its config changed while it ran", trigger_id)
            return
        if not await workflow_runnable(conn, locked["workflow_id"]):
            return
        if isinstance(outcome, _Failure):
            await _record_failure(conn, trigger_id, locked["consecutive_failures"], outcome)
            return
        if _needs_baseline(locked["baseline_done"], locked["poll_state"], outcome):
            await _baseline(conn, snapshot["workspace_id"], trigger_id, outcome)
        elif not outcome.has_payloads:
            logger.info("poll of trigger %s dropped: its read was a Baseline's", trigger_id)
            return
        else:
            await _start_new(ctx, conn, snapshot, trigger_id, outcome.candidates)
        if locked["consecutive_failures"]:
            await conn.execute(
                triggers.update().where(triggers.c.id == trigger_id).values(consecutive_failures=0)
            )


async def _read_trigger(ctx: JobContext, trigger_id: uuid.UUID) -> Any:
    """The Trigger as it is when the poll starts, or None when there is nothing to poll."""
    async with ctx.engine.connect() as conn:
        row = (
            (
                await conn.execute(
                    select(
                        triggers.c.workspace_id,
                        triggers.c.workflow_id,
                        triggers.c.kind,
                        triggers.c.disabled_at,
                        triggers.c.config,
                        triggers.c.baseline_done,
                        triggers.c.poll_state,
                    ).where(triggers.c.id == trigger_id)
                )
            )
            .mappings()
            .one_or_none()
        )
    if row is None or row["kind"] != "poll" or row["disabled_at"] is not None:
        return None
    return row


async def _fetch_any(
    ctx: JobContext, trigger_id: uuid.UUID, snapshot: Any, config: AnyPollConfig
) -> _Fetched | _Failure:
    if isinstance(config, ImapPollConfig):
        return await _fetch_imap(ctx, trigger_id, snapshot, config)
    return await _fetch(ctx, snapshot["workspace_id"], config)


async def _fetch(
    ctx: JobContext, workspace_id: uuid.UUID, config: PollConfig
) -> _Fetched | _Failure:
    """The request, then the items and their keys: the distinct candidates in item order, or the
    _Failure that ends this poll."""
    request = config.request
    url = _with_query(request.url, request.query)
    headers = dict(request.headers)
    redactor = Redactor()
    if request.credential_id is not None:
        credentials = EngineCredentials(
            ctx.api_engine, ctx.keyring, redactor, workspace_id, ctx.http
        )
        bound = await bind_credential(credentials, request.credential_id, url, headers)
        if isinstance(bound, Fail):
            return _Failure(bound.error_class, bound.message)
        url, headers = bound

    try:
        response = await ctx.http.request(
            request.method, url, headers=headers, content=None, timeout_s=POLL_TIMEOUT_S
        )
    except OutboundBlocked as exc:
        return _Failure(exc.code, exc.message)
    except OutboundTransportError as exc:
        return _Failure(exc.kind, exc.message)
    if not 200 <= response.status < 300:
        host = urlsplit(response.url).hostname or ""
        return _Failure(f"http_{response.status}", f"HTTP {response.status} from {host}")

    body = parse_body(response.headers, response.body)
    try:
        listed = await ctx.expressions.evaluate(config.items, body)
    except ExpressionError as exc:
        return _Failure(exc.code, exc.message)
    items = _as_items(listed)
    if items is None:
        return _Failure("items_not_array", "the items expression did not give an array")

    candidates: list[_Candidate] = []
    hashes: set[str] = set()
    for item in items:
        try:
            key = await ctx.expressions.evaluate(config.dedupe_key, item)
        except ExpressionError as exc:
            return _Failure(exc.code, exc.message)
        if not _valid_key(key):
            return _Failure(
                "dedupe_key_invalid", "the dedupe_key expression must give a string or a number"
            )
        digest = key_hash(key)
        if digest in hashes:
            continue
        hashes.add(digest)
        payload = {"item": redactor.scrub(item), "key": redactor.scrub(key)}
        candidates.append(_Candidate(key=key, hash=digest, payload=payload))
    return _Fetched(candidates)


async def _fetch_imap(
    ctx: JobContext, trigger_id: uuid.UUID, snapshot: Any, config: ImapPollConfig
) -> _Fetched | _Failure:
    """The mailbox's newest UIDs, then the messages among them the seen-set does not hold. A
    Baseline, or a mailbox whose UIDVALIDITY changed, reads no messages."""
    redactor = Redactor()
    account = await _imap_account(ctx, snapshot["workspace_id"], config, redactor)
    if isinstance(account, _Failure):
        return account
    try:
        listing = await list_recent_uids(account, config.mailbox, config.search, policy=ctx.policy)
    except ImapError as exc:
        return _Failure(exc.code, redactor.scrub_text(exc.message))

    validity = listing.uidvalidity
    state = {"uidvalidity": validity}
    keys = [(uid, f"{validity}:{uid}") for uid in listing.uids]
    digests = {uid: key_hash(key) for uid, key in keys}
    if _needs_baseline(snapshot["baseline_done"], snapshot["poll_state"], _Fetched([], state)):
        candidates = [_Candidate(key=key, hash=digests[uid], payload=None) for uid, key in keys]
        return _Fetched(candidates, state, has_payloads=False)

    seen = await _seen_hashes(ctx, trigger_id, list(digests.values()))
    unseen = [uid for uid, _ in keys if digests[uid] not in seen]
    try:
        messages = await fetch_messages(
            account, config.mailbox, unseen, uidvalidity=validity, policy=ctx.policy
        )
    except ImapError as exc:
        return _Failure(exc.code, redactor.scrub_text(exc.message))
    by_uid = {message.uid: message for message in messages}
    candidates = [
        _Candidate(
            key=f"{validity}:{uid}",
            hash=digests[uid],
            payload=redactor.scrub(by_uid[uid].payload()),
        )
        for uid in unseen
        if uid in by_uid
    ]
    return _Fetched(candidates, state)


async def _imap_account(
    ctx: JobContext, workspace_id: uuid.UUID, config: ImapPollConfig, redactor: Redactor
) -> ImapAccount | _Failure:
    """The connection details of the Trigger's `imap` Credential. Its password is registered with
    the redactor before anything else sees it."""
    credentials = EngineCredentials(ctx.api_engine, ctx.keyring, redactor, workspace_id, ctx.http)
    try:
        credential = await credentials.get(config.credential_id)
    except MissingCredential:
        return _Failure("missing_credential", "the credential does not exist in this workspace")
    except CredentialUnreadable:
        return _Failure("credential_unreadable", "the credential could not be decrypted")
    if credential.kind != "imap":
        return _Failure("credential_kind_mismatch", "the credential is not an imap credential")
    secret = credential.secret
    security = secret["security"]
    if security not in _IMAP_SECURITY:
        return _Failure("credential_unreadable", "the credential has an unexpected shape")
    return ImapAccount(
        host=secret["host"],
        port=int(secret["port"]),
        username=secret["username"],
        password=secret["password"],
        security=cast(Security, security),
    )


async def _seen_hashes(ctx: JobContext, trigger_id: uuid.UUID, hashes: list[str]) -> set[str]:
    async with ctx.engine.connect() as conn:
        found = await conn.execute(
            select(poll_seen_keys.c.key_hash).where(
                poll_seen_keys.c.trigger_id == trigger_id,
                poll_seen_keys.c.key_hash.in_(hashes),
            )
        )
        return set(found.scalars())


def _needs_baseline(baseline_done: bool, poll_state: Any, outcome: _Fetched) -> bool:
    """A Baseline is needed when the Trigger has none yet, or its mailbox was renumbered (the
    UIDVALIDITY the read reports is not the one kept)."""
    if not baseline_done:
        return True
    return _uidvalidity(poll_state) != _uidvalidity(outcome.state)


def _uidvalidity(state: Any) -> Any:
    if not isinstance(state, dict):
        return None
    return cast(dict[str, Any], state).get("uidvalidity")


def _as_items(listed: Any) -> list[Any] | None:
    """The items of an items expression. JSONata returns a one-element array path as its element,
    so a single object is one item. Any other value that is not an array is refused."""
    if isinstance(listed, list):
        return cast(list[Any], listed)
    if isinstance(listed, dict):
        return [listed]
    return None


def _valid_key(key: Any) -> bool:
    if isinstance(key, bool):
        return False
    if isinstance(key, str):
        return 0 < len(key) <= MAX_KEY_CHARS
    if isinstance(key, int):
        return True
    if isinstance(key, float):
        return math.isfinite(key)
    return False


def _with_query(url: str, query: dict[str, str]) -> str:
    if not query:
        return url
    parts = urlsplit(url)
    extra = urlencode(list(query.items()))
    joined = f"{parts.query}&{extra}" if parts.query else extra
    return urlunsplit((parts.scheme, parts.netloc, parts.path, joined, parts.fragment))


async def _record_failure(
    conn: AsyncConnection, trigger_id: uuid.UUID, failures: int, failure: _Failure
) -> None:
    count = failures + 1
    values: dict[str, Any] = {"consecutive_failures": count}
    if count >= MAX_CONSECUTIVE_FAILURES:
        values.update(
            disabled_at=APP_NOW,
            next_fire_at=None,
            disabled_reason=(
                f"disabled after {MAX_CONSECUTIVE_FAILURES} consecutive failures; "
                f"the last was {failure.code}: {failure.message}"
            ),
        )
        logger.warning("poll trigger %s disabled after %d failures", trigger_id, count)
    await conn.execute(triggers.update().where(triggers.c.id == trigger_id).values(**values))


async def _baseline(
    conn: AsyncConnection,
    workspace_id: uuid.UUID,
    trigger_id: uuid.UUID,
    outcome: _Fetched,
) -> None:
    """Record every key as seen and start nothing. The IMAP source's UIDVALIDITY is kept too."""
    if outcome.candidates:
        await conn.execute(
            pg_insert(poll_seen_keys)
            .values([_seen_row(workspace_id, trigger_id, cand) for cand in outcome.candidates])
            .on_conflict_do_nothing(index_elements=["trigger_id", "key_hash"])
        )
    values: dict[str, Any] = {"baseline_done": True}
    if outcome.state is not None:
        values["poll_state"] = outcome.state
    await conn.execute(triggers.update().where(triggers.c.id == trigger_id).values(**values))


async def _start_new(
    ctx: JobContext,
    conn: AsyncConnection,
    snapshot: Any,
    trigger_id: uuid.UUID,
    candidates: list[_Candidate],
) -> None:
    """Start one Run for each unseen key, in item order, at most MAX_NEW_PER_POLL of them. A key
    that is beyond the cap is not recorded, so the next poll takes it."""
    hashes = [cand.hash for cand in candidates]
    if not hashes:
        return
    known = set(
        (
            await conn.execute(
                select(poll_seen_keys.c.key_hash).where(
                    poll_seen_keys.c.trigger_id == trigger_id,
                    poll_seen_keys.c.key_hash.in_(hashes),
                )
            )
        ).scalars()
    )
    fresh = [cand for cand in candidates if cand.hash not in known][:MAX_NEW_PER_POLL]
    for cand in fresh:
        try:
            await _start_one(ctx, conn, snapshot, trigger_id, cand)
        except _REFUSALS as exc:
            logger.warning("poll trigger %s started no more runs this poll: %s", trigger_id, exc)
            return


async def _start_one(
    ctx: JobContext,
    conn: AsyncConnection,
    snapshot: Any,
    trigger_id: uuid.UUID,
    cand: _Candidate,
) -> None:
    """Record the key and create its Run in one savepoint. A refusal propagates and rolls both back.
    A Run that already exists for the key (its idempotency key) leaves the key recorded."""
    async with conn.begin_nested():
        inserted = (
            await conn.execute(
                pg_insert(poll_seen_keys)
                .values(_seen_row(snapshot["workspace_id"], trigger_id, cand))
                .on_conflict_do_nothing(index_elements=["trigger_id", "key_hash"])
                .returning(poll_seen_keys.c.key_hash)
            )
        ).first()
        if inserted is None:
            return
        try:
            async with conn.begin_nested():
                await create_run(
                    conn,
                    workspace_id=snapshot["workspace_id"],
                    workflow_id=snapshot["workflow_id"],
                    trigger_kind="poll",
                    trigger_payload=cand.payload,
                    catalog=ctx.catalog,
                    idempotency_key=run_idempotency_key(trigger_id, cand.key),
                )
        except IntegrityError:
            logger.info("poll trigger %s: key %s already has a run", trigger_id, cand.hash)


def _seen_row(workspace_id: uuid.UUID, trigger_id: uuid.UUID, cand: _Candidate) -> dict[str, Any]:
    return {
        "id": new_id(),
        "workspace_id": workspace_id,
        "trigger_id": trigger_id,
        "key_hash": cand.hash,
    }
