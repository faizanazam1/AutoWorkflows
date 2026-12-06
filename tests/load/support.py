"""Helpers for the load tests: workspaces, worker processes, waiting for Runs, and measurements.

Every measurement reads the database's own timestamps (`started_at`, `finished_at`, `available_at`),
which come from app_now(): clock_timestamp() here, since the load fixtures install no fake clock.
"""

from __future__ import annotations

import asyncio
import math
import os
import signal
import sys
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import AsyncEngine

from autoworkflows.infra.ids import new_id
from autoworkflows.infra.schema import memberships, users, workspaces
from autoworkflows.infra.settings import DEV_SECRET_KEYS
from tests.harness.database import TestDatabase

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKER_EXIT_TIMEOUT_S = 60
RUN_TIMEOUT_S = 600
POLL_S = 0.1


async def create_workspaces(owner: AsyncEngine, count: int, prefix: str) -> list[uuid.UUID]:
    """Workspaces with one owner each, inserted in one transaction. Owners are not used to log in;
    the tests act as them through AsWorkspace."""
    ids: list[uuid.UUID] = []
    async with owner.begin() as conn:
        for number in range(count):
            ws_id, user_id = new_id(), new_id()
            await conn.execute(
                insert(workspaces).values(id=ws_id, name=f"{prefix} {number}", kind="normal")
            )
            await conn.execute(
                insert(users).values(
                    id=user_id, email=f"owner-{user_id}@example.test", password_hash=None
                )
            )
            await conn.execute(
                insert(memberships).values(
                    id=new_id(), workspace_id=ws_id, user_id=user_id, role="owner"
                )
            )
            ids.append(ws_id)
    return ids


async def spawn_workers(
    db: TestDatabase, *, count: int, concurrency: int, tag: str
) -> list[asyncio.subprocess.Process]:
    """Start `count` worker processes (tests/load/worker_entry.py), each with `concurrency`
    Steps in flight. Their environment is the test's, minus the variables that would arm faults."""
    base = {
        key: value
        for key, value in os.environ.items()
        if key not in ("FAILPOINTS", "DATABASE_URL", "AW_WORKER_ID", "AW_CONCURRENCY", "AW_MODE")
    }
    base.update(DATABASE_URL=db.owner_url, SECRET_KEYS=DEV_SECRET_KEYS)
    processes = []
    for number in range(count):
        env = {**base, "AW_WORKER_ID": f"{tag}-{number}", "AW_CONCURRENCY": str(concurrency)}
        processes.append(
            await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "tests.load.worker_entry",
                cwd=REPO_ROOT,
                env=env,
            )
        )
    return processes


async def stop_workers(processes: Sequence[asyncio.subprocess.Process]) -> list[int | None]:
    """SIGTERM each worker and wait for it. Returns the exit codes; a worker that does not exit
    in time is killed, and its code is None. Safe to call after a failure."""
    for process in processes:
        if process.returncode is None:
            process.send_signal(signal.SIGTERM)
    codes: list[int | None] = []
    for process in processes:
        try:
            codes.append(await asyncio.wait_for(process.wait(), WORKER_EXIT_TIMEOUT_S))
        except TimeoutError:
            process.kill()
            await process.wait()
            codes.append(None)
    return codes


async def wait_for_runs(
    owner: AsyncEngine,
    workspace_ids: Sequence[uuid.UUID],
    expected: int,
    processes: Sequence[asyncio.subprocess.Process],
) -> None:
    """Poll until `expected` Runs of these Workspaces are finished. A worker that exits early
    fails the wait, so a crashed worker is not mistaken for a slow one."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + RUN_TIMEOUT_S
    query = text(
        "SELECT count(*) FROM runs WHERE workspace_id = ANY(CAST(:ids AS uuid[])) "
        "AND status NOT IN ('queued', 'running')"
    )
    ids = [str(ws) for ws in workspace_ids]
    while True:
        for process in processes:
            if process.returncode is not None:
                raise AssertionError(f"a worker exited early with code {process.returncode}")
        async with owner.connect() as conn:
            finished = int((await conn.execute(query, {"ids": ids})).scalar_one())
        if finished >= expected:
            return
        if loop.time() > deadline:
            raise AssertionError(f"only {finished} of {expected} Runs finished in time")
        await asyncio.sleep(POLL_S)


async def run_statuses(owner: AsyncEngine, workspace_ids: Sequence[uuid.UUID]) -> dict[str, int]:
    async with owner.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT status, count(*) FROM runs "
                    "WHERE workspace_id = ANY(CAST(:ids AS uuid[])) GROUP BY status"
                ),
                {"ids": [str(ws) for ws in workspace_ids]},
            )
        ).all()
    return {status: int(count) for status, count in rows}


@dataclass(frozen=True)
class StepWindow:
    """The succeeded Steps of some Workspaces: how many, and the first claim to the last finish."""

    steps: int
    first_claim: Any
    last_finish: Any

    @property
    def span_s(self) -> float:
        return float((self.last_finish - self.first_claim).total_seconds())


async def step_window(owner: AsyncEngine, workspace_ids: Sequence[uuid.UUID]) -> StepWindow:
    async with owner.connect() as conn:
        steps, first, last = (
            await conn.execute(
                text(
                    "SELECT count(*), min(started_at), max(finished_at) FROM step_runs "
                    "WHERE workspace_id = ANY(CAST(:ids AS uuid[])) AND status = 'succeeded'"
                ),
                {"ids": [str(ws) for ws in workspace_ids]},
            )
        ).one()
    return StepWindow(steps=int(steps), first_claim=first, last_finish=last)


async def queue_lags(owner: AsyncEngine, workspace_ids: Sequence[uuid.UUID]) -> list[float]:
    """Seconds from a Step's availability to its first Attempt's start, per Step of these
    Workspaces. The first Attempt starts right after the claim, so this is the claim lag plus the
    worker's own pre-execute work (a few ms for the trivial Steps here)."""
    async with owner.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT EXTRACT(EPOCH FROM (started_at - available_at)) FROM step_runs "
                    "WHERE workspace_id = ANY(CAST(:ids AS uuid[])) "
                    "AND started_at IS NOT NULL AND available_at IS NOT NULL"
                ),
                {"ids": [str(ws) for ws in workspace_ids]},
            )
        ).all()
    return [max(0.0, float(row[0])) for row in rows]


def percentile(values: Sequence[float], pct: float) -> float:
    """Nearest-rank percentile of a non-empty sequence."""
    if not values:
        raise ValueError("percentile of no values")
    ordered = sorted(values)
    rank = max(1, math.ceil(pct / 100 * len(ordered)))
    return ordered[rank - 1]


def report(label: str, **fields: float | int | str) -> None:
    """One measurement line, printed by `make load` (run with -s) for the design doc."""
    parts = []
    for key, value in fields.items():
        parts.append(f"{key}={value:.3f}" if isinstance(value, float) else f"{key}={value}")
    print(f"[load] {label}: " + " ".join(parts), flush=True)
