"""Outbound token buckets (spec "Outbound integrations and protection", ticket 38).

A bucket holds up to `capacity` tokens and refills at capacity / per_seconds tokens a second. The
refill is computed in SQL from app_now() and the bucket's updated_at, the time of its last grant
(ADR-0008), so the clock stays in the database.

A take is one upsert. Its ON CONFLICT ... WHERE locks the row, refills it and debits one token in
the same statement, so concurrent takers never overdraw. A denied take writes nothing: the refill
is a closed form of (tokens, updated_at), so it stays right when read later.

Used by the engine (a Step's bucket, before its Attempt begins) and by webhook intake (one bucket
per Trigger). Both pass their own transaction, so the caller's role decides what it may touch.
"""

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from autoworkflows.infra.ids import new_id

# The refilled token count of the bucket row, as it is now. The table name refers to the existing
# row inside ON CONFLICT, and to the row itself in the plain SELECT below.
_REFILLED = (
    "least(CAST(:capacity AS double precision), "
    "rate_limit_buckets.tokens + CAST(:rate AS double precision) * "
    "CAST(extract(epoch from app_now() - rate_limit_buckets.updated_at) "
    "AS double precision))"
)

# RETURNING a row means the token was taken. A conflicting row that cannot pay (WHERE false)
# returns nothing, and nothing is written.
_TAKE_SQL = text(
    f"""
    INSERT INTO rate_limit_buckets (id, workspace_id, bucket_key, tokens, updated_at)
    VALUES (:id, :workspace_id, :bucket_key,
            CAST(:capacity AS double precision) - 1, app_now())
    ON CONFLICT (workspace_id, bucket_key) DO UPDATE
    SET tokens = {_REFILLED} - 1, updated_at = app_now()
    WHERE {_REFILLED} >= 1
    RETURNING tokens
    """
)

# Seconds until one whole token is available, from the row a denied take left in place.
_WAIT_SQL = text(
    f"""
    SELECT greatest(0, (1 - {_REFILLED}) / CAST(:rate AS double precision))
    FROM rate_limit_buckets
    WHERE workspace_id = :workspace_id AND bucket_key = :bucket_key
    """
)


async def take_token(
    conn: AsyncConnection,
    workspace_id: uuid.UUID,
    bucket_key: str,
    *,
    capacity: int,
    per_seconds: float,
) -> float | None:
    """Take one token from the bucket. Returns None when it was taken. Otherwise returns the
    seconds until one token is available (never negative)."""
    if capacity < 1 or per_seconds <= 0:
        raise ValueError("a bucket needs a capacity of at least 1 and a positive period")
    rate = capacity / per_seconds
    params = {
        "capacity": float(capacity),
        "rate": rate,
        "workspace_id": workspace_id,
        "bucket_key": bucket_key,
    }
    granted = (await conn.execute(_TAKE_SQL, {**params, "id": new_id()})).first()
    if granted is not None:
        return None
    wait = (await conn.execute(_WAIT_SQL, params)).scalar_one()
    return float(wait)
