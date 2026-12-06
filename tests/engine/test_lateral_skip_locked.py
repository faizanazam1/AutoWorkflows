"""Spike (ticket 41): `FOR UPDATE SKIP LOCKED` inside a LATERAL per-Workspace pick, on the real
Postgres 17 container. The findings are in docs/agents/spike-lateral-skip-locked.md.

Two SQL shapes are compared on the same data:

- NAIVE: the ORDER BY on the Workspace sits above the LATERAL join. The planner may evaluate the
  LATERAL for every Workspace before it sorts, which would lock a Step in every Workspace.
- SORTED: the Workspaces are sorted first, in a MATERIALIZED CTE, so the LATERAL is driven lazily
  in that order and the LIMIT stops it at the first Workspace that yields a Step.

The test asserts the property the claim needs, using a second transaction as the observer: after
one pick (its transaction still open), exactly one Step row is locked. Every other unlocked row
is still visible through SKIP LOCKED. The claim query in engine/queue.py uses the SORTED shape.
"""

import asyncio
from typing import Any

import pytest
from sqlalchemy import text

from tests.harness.database import TestDatabase

WORKSPACES = 3
STEPS_PER_WORKSPACE = 4

NAIVE_PICK = """
SELECT w.id AS workspace_id, p.id AS step_id
FROM spike_ws w
CROSS JOIN LATERAL (
  SELECT s.id FROM spike_step s
  WHERE s.workspace_id = w.id
    AND s.status = 'queued' AND s.available_at <= app_now()
    AND w.running_steps < w.max_running_steps
  ORDER BY s.available_at, s.id
  LIMIT 1
  FOR UPDATE OF s SKIP LOCKED
) p
ORDER BY w.last_claimed_at NULLS FIRST, w.id
LIMIT 1
"""

SORTED_PICK = """
WITH ws AS MATERIALIZED (
  SELECT id, running_steps, max_running_steps
  FROM spike_ws
  ORDER BY last_claimed_at NULLS FIRST, id
)
SELECT w.id AS workspace_id, p.id AS step_id
FROM ws w
CROSS JOIN LATERAL (
  SELECT s.id FROM spike_step s
  WHERE s.workspace_id = w.id
    AND s.status = 'queued' AND s.available_at <= app_now()
    AND w.running_steps < w.max_running_steps
  ORDER BY s.available_at, s.id
  LIMIT 1
  FOR UPDATE OF s SKIP LOCKED
) p
LIMIT 1
"""


async def _setup(db: TestDatabase) -> None:
    async with db.owner_engine.begin() as conn:
        await conn.execute(
            text(
                """
                CREATE TABLE spike_ws (
                  id int PRIMARY KEY,
                  running_steps int NOT NULL DEFAULT 0,
                  max_running_steps int NOT NULL DEFAULT 3,
                  last_claimed_at timestamptz NULL
                )
                """
            )
        )
        await conn.execute(
            text(
                """
                CREATE TABLE spike_step (
                  id int PRIMARY KEY,
                  workspace_id int NOT NULL REFERENCES spike_ws (id),
                  status text NOT NULL,
                  available_at timestamptz NOT NULL
                )
                """
            )
        )
        await conn.execute(text("GRANT SELECT, UPDATE ON spike_ws, spike_step TO aw_engine"))
        for ws in range(1, WORKSPACES + 1):
            await conn.execute(text("INSERT INTO spike_ws (id) VALUES (:id)"), {"id": ws})
            for k in range(STEPS_PER_WORKSPACE):
                step = ws * 100 + k
                await conn.execute(
                    text(
                        "INSERT INTO spike_step (id, workspace_id, status, available_at) "
                        "VALUES (:id, :ws, 'queued', app_now())"
                    ),
                    {"id": step, "ws": ws},
                )


async def _pick(conn: Any, shape: str) -> tuple[int, int] | None:
    row = (await conn.execute(text(shape))).one_or_none()
    return None if row is None else (row.workspace_id, row.step_id)


async def _claim(conn: Any) -> tuple[int, int] | None:
    """A pick and the claim's own write, in one transaction, as engine/queue.py does it."""
    picked = await _pick(conn, SORTED_PICK)
    if picked is not None:
        await conn.execute(
            text("UPDATE spike_step SET status = 'running' WHERE id = :id"), {"id": picked[1]}
        )
    return picked


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param(
            NAIVE_PICK,
            id="naive",
            marks=pytest.mark.xfail(
                strict=True,
                reason="the planner evaluates the LATERAL for every Workspace: one Step per "
                "Workspace is locked (docs/agents/spike-lateral-skip-locked.md)",
            ),
        ),
        pytest.param(SORTED_PICK, id="sorted"),
    ],
)
async def test_one_pick_locks_exactly_one_step_row(db: TestDatabase, shape: str) -> None:
    """The observer's count of unlocked Step rows drops by exactly one per open pick."""
    await _setup(db)
    total = WORKSPACES * STEPS_PER_WORKSPACE
    async with db.engine_engine.connect() as holder, holder.begin():
        picked = await _pick(holder, shape)
        assert picked is not None
        # The pick's transaction is still open here, so its row lock is still held.
        async with db.engine_engine.connect() as observer, observer.begin():
            unlocked = (
                await observer.execute(text("SELECT id FROM spike_step FOR UPDATE SKIP LOCKED"))
            ).all()
    # All but the one row the pick holds: the LATERAL locked nothing in other Workspaces.
    assert len(unlocked) == total - 1, shape


async def test_sorted_shape_picks_the_least_recently_claimed_workspace(db: TestDatabase) -> None:
    await _setup(db)
    async with db.engine_engine.begin() as conn:
        await conn.execute(text("UPDATE spike_ws SET last_claimed_at = app_now() WHERE id = 1"))
    async with db.engine_engine.connect() as conn, conn.begin():
        picked = await _pick(conn, SORTED_PICK)
    assert picked is not None
    assert picked[0] == 2, "workspace 1 was just claimed, so 2 is next in round-robin order"


async def test_concurrent_picks_never_return_the_same_step(db: TestDatabase) -> None:
    """Claimers run at once, each in its own open transaction, so SKIP LOCKED is what keeps them
    apart. Every pick succeeds, each returns one row, and no Step is picked twice."""
    await _setup(db)
    claimers = WORKSPACES * STEPS_PER_WORKSPACE

    async def claim(barrier: asyncio.Event) -> tuple[int, int] | None:
        async with db.engine_engine.connect() as conn, conn.begin():
            await barrier.wait()
            return await _claim(conn)

    barrier = asyncio.Event()
    tasks = [asyncio.create_task(claim(barrier)) for _ in range(claimers)]
    await asyncio.sleep(0.05)
    barrier.set()
    results = await asyncio.gather(*tasks)

    picked_steps = [result[1] for result in results if result is not None]
    assert len(picked_steps) == claimers
    assert len(set(picked_steps)) == claimers
