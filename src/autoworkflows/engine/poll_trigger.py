"""The `poll_trigger` Job: one poll of a polling Trigger (ticket 54, spec "Triggers";
engine-design.md "Polling").

The scheduler enqueues it (triggers/poll.py). It runs in three parts:
  1. Read the Trigger and its config, then make the request outside any transaction. The
     credential is bound and the request goes through the SSRF-guarded client, both by the HTTP
     Node's own code (nodes/http.py). The items and their dedupe keys are then evaluated.
  2. Lock the Trigger row. If it was disabled, or its config changed while the request ran, the
     result is dropped: it was made for a config that no longer applies.
  3. Record the outcome in one transaction. A failure counts toward the 10-failure disable. The
     Baseline records every key and starts nothing. Otherwise each new key is inserted into the
     seen-set, and its Run is created in a savepoint with it: a refusal rolls both back, so the
     key is picked up by a later poll.

A failed poll (an HTTP error status, a refused URL, an Expression error, items that are not an
array, a key that is not a string or number) is a failed poll, not a failed Job. The Job completes,
so its attempts are not spent on it.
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
from autoworkflows.infra.schema import APP_NOW, poll_seen_keys, triggers
from autoworkflows.nodes.http import bind_credential, parse_body
from autoworkflows.nodes.sdk import Fail, OutboundBlocked, OutboundTransportError
from autoworkflows.runs import ConcurrencyLimitReached, RunCreationError, StorageFull, create_run
from autoworkflows.runs.quotas import QuotaExceeded
from autoworkflows.triggers.cron import STORED_CONFIG_MIN_INTERVAL_S, workflow_runnable
from autoworkflows.triggers.poll import (
    KIND,
    MAX_CONSECUTIVE_FAILURES,
    MAX_KEY_CHARS,
    MAX_NEW_PER_POLL,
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
_REFUSALS = (ConcurrencyLimitReached, QuotaExceeded, RunCreationError, StorageFull)


@dataclass(frozen=True)
class _Failure:
    code: str
    message: str


@dataclass(frozen=True)
class _Candidate:
    """One distinct item of a poll. `key` is the raw dedupe key, which is hashed. `item` and
    `payload_key` are the scrubbed forms that the Run's trigger payload holds."""

    key: Any
    hash: str
    item: Any
    payload_key: Any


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

    outcome = await _fetch(ctx, snapshot["workspace_id"], config)

    async with ctx.engine.begin() as conn:
        locked = (
            (
                await conn.execute(
                    select(
                        triggers.c.config,
                        triggers.c.workflow_id,
                        triggers.c.baseline_done,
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
        if not locked["baseline_done"]:
            await _baseline(conn, snapshot["workspace_id"], trigger_id, outcome)
        else:
            await _start_new(ctx, conn, snapshot, trigger_id, outcome)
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
                    ).where(triggers.c.id == trigger_id)
                )
            )
            .mappings()
            .one_or_none()
        )
    if row is None or row["kind"] != "poll" or row["disabled_at"] is not None:
        return None
    return row


async def _fetch(ctx: JobContext, workspace_id: uuid.UUID, config: PollConfig) -> Any:
    """The request, then the items and their keys: a list of distinct candidates in item order,
    or the _Failure that ends this poll."""
    request = config.request
    url = _with_query(request.url, request.query)
    headers = dict(request.headers)
    redactor = Redactor()
    if request.credential_id is not None:
        credentials = EngineCredentials(ctx.api_engine, ctx.keyring, redactor, workspace_id)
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
        candidates.append(
            _Candidate(
                key=key,
                hash=digest,
                item=redactor.scrub(item),
                payload_key=redactor.scrub(key),
            )
        )
    return candidates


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
    candidates: list[_Candidate],
) -> None:
    """Record every key as seen and start nothing."""
    if candidates:
        await conn.execute(
            pg_insert(poll_seen_keys)
            .values([_seen_row(workspace_id, trigger_id, cand) for cand in candidates])
            .on_conflict_do_nothing(index_elements=["trigger_id", "key_hash"])
        )
    await conn.execute(
        triggers.update().where(triggers.c.id == trigger_id).values(baseline_done=True)
    )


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
                    trigger_payload={"item": cand.item, "key": cand.payload_key},
                    catalog=ctx.catalog,
                    quotas=ctx.quotas,
                    space=ctx.space,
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
