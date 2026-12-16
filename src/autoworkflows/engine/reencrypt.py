"""The `reencrypt_credentials` Job: moves every credential and the canary to the keyring's current
key (spec "Secrets", ticket 33).

An operator prepends a new first key to SECRET_KEYS and restarts. New writes use it at once. The
Job then walks the rows still on an older key version, in id order, in batches. Each batch is one
transaction on the engine role (BYPASSRLS, which is why only this package does it), locks its rows
with FOR UPDATE SKIP LOCKED, decrypts each with the old key and encrypts with the current key and
a fresh nonce under the same AAD. A row that cannot be decrypted (its key was removed too early, or
it is corrupt) is skipped, its id is logged, and the Job fails with those ids so the failure is in
the jobs table. Nothing about the secret is logged or stored.

The Job is enqueued at worker start when any credential or the canary is on an older version. Its
dedupe_key is `reencrypt:<current version>`, so each rotation gets one Job.
"""

import logging
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.engine.jobs import JobContext
from autoworkflows.infra.crypto import (
    CANARY_AAD,
    CANARY_PLAINTEXT,
    DecryptionError,
    Keyring,
    credential_aad,
)
from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import APP_NOW, credentials, crypto_canary

logger = logging.getLogger("autoworkflows.engine.reencrypt")

KIND = "reencrypt_credentials"

_ENQUEUE_SQL = text(
    """
    INSERT INTO jobs (id, kind, payload, status, available_at, attempt, dedupe_key, created_at)
    SELECT :id, 'reencrypt_credentials', '{}'::jsonb, 'queued', app_now(), 0, :dedupe_key, app_now()
    WHERE EXISTS (SELECT 1 FROM credentials WHERE key_version <> :current)
       OR EXISTS (SELECT 1 FROM crypto_canary WHERE key_version <> :current)
    ON CONFLICT (dedupe_key) DO NOTHING
    RETURNING id
    """
)


@dataclass
class ReencryptResult:
    """What one run did. `skipped` lists the ids of rows that could not be decrypted."""

    moved: int = 0
    skipped: list[uuid.UUID] = field(default_factory=list[uuid.UUID])
    canary_ok: bool = True


async def enqueue_if_needed(conn: AsyncConnection, keyring: Keyring) -> bool:
    """Insert this rotation's Job when a credential or the canary is on an older key version.
    True when this call inserted it. Any worker may call it; the dedupe_key makes it once."""
    inserted = await conn.execute(
        _ENQUEUE_SQL,
        {
            "id": new_id(),
            "dedupe_key": f"reencrypt:{keyring.current_version}",
            "current": keyring.current_version,
        },
    )
    return inserted.first() is not None


async def reencrypt_credentials(ctx: JobContext) -> None:
    """The Job handler. Raises after the whole scan when any row could not be decrypted, so the
    Job is recorded as failed with the ids of those rows."""
    result = ReencryptResult()
    result.canary_ok = await _reencrypt_canary(ctx)

    after: uuid.UUID | None = None
    while True:
        batch, last_id = await _batch(ctx, after, result)
        if len(batch) < ctx.batch_size:
            break
        after = last_id
        await ctx.renew()

    if result.skipped or not result.canary_ok:
        parts: list[str] = []
        if result.skipped:
            ids = ", ".join(str(credential_id) for credential_id in result.skipped)
            parts.append(f"{len(result.skipped)} credential(s) could not be decrypted: {ids}")
        if not result.canary_ok:
            parts.append("the canary could not be decrypted")
        raise RuntimeError("; ".join(parts))


async def _batch(
    ctx: JobContext, after: uuid.UUID | None, result: ReencryptResult
) -> tuple[list[uuid.UUID], uuid.UUID | None]:
    """One transaction: re-encrypt up to batch_size stale rows with id > after. Returns the ids
    seen (moved or skipped) and the last id, which is the next cursor."""
    current = ctx.keyring.current_version
    async with ctx.engine.begin() as conn:
        query = (
            select(
                credentials.c.id,
                credentials.c.workspace_id,
                credentials.c.key_version,
                credentials.c.nonce,
                credentials.c.ciphertext,
            )
            .where(credentials.c.key_version != current)
            .order_by(credentials.c.id)
            .limit(ctx.batch_size)
            .with_for_update(skip_locked=True)
        )
        if after is not None:
            query = query.where(credentials.c.id > after)
        rows = (await conn.execute(query)).all()
        for row in rows:
            aad = credential_aad(row.workspace_id, row.id)
            try:
                plaintext = ctx.keyring.decrypt(row.key_version, row.nonce, row.ciphertext, aad)
            except DecryptionError:
                logger.warning("credential %s could not be decrypted; skipped", row.id)
                result.skipped.append(row.id)
                continue
            version, nonce, ciphertext = ctx.keyring.encrypt(plaintext, aad)
            await conn.execute(
                update(credentials)
                .where(credentials.c.id == row.id)
                .values(key_version=version, nonce=nonce, ciphertext=ciphertext, updated_at=APP_NOW)
            )
            result.moved += 1
    ids = [row.id for row in rows]
    return ids, (ids[-1] if ids else None)


async def _reencrypt_canary(ctx: JobContext) -> bool:
    """Re-encrypt the canary under the current key. False when it cannot be decrypted."""
    current = ctx.keyring.current_version
    async with ctx.engine.begin() as conn:
        row = (
            await conn.execute(
                select(
                    crypto_canary.c.key_version, crypto_canary.c.nonce, crypto_canary.c.ciphertext
                )
                .where(crypto_canary.c.id == 1, crypto_canary.c.key_version != current)
                .with_for_update()
            )
        ).one_or_none()
        if row is None:
            return True
        try:
            plaintext = ctx.keyring.decrypt(row.key_version, row.nonce, row.ciphertext, CANARY_AAD)
        except DecryptionError:
            logger.warning("the encryption canary could not be decrypted; left unchanged")
            return False
        if plaintext != CANARY_PLAINTEXT:
            return False
        version, nonce, ciphertext = ctx.keyring.encrypt(plaintext, CANARY_AAD)
        await conn.execute(
            update(crypto_canary)
            .where(crypto_canary.c.id == 1)
            .values(key_version=version, nonce=nonce, ciphertext=ciphertext)
        )
    return True
