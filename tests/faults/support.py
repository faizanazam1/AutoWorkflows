"""Helpers for the seam B fault tests: worker subprocesses, and reads of what they committed.

The tests read results through the API (runs, steps, attempts, events), as seam A does. The
database is touched directly only to wait for a killed worker's connection to close.
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from autoworkflows.infra.settings import DEV_SECRET_KEYS
from tests.harness.database import TestDatabase

REPO_ROOT = Path(__file__).resolve().parents[2]
RUNS = "/api/v1/runs"
WORKER_TIMEOUT_S = 60
# Short, so a worker that sleeps through an Attempt renews its lease (and meets a failpoint in
# the heartbeat) well before the Step ends.
SUBPROCESS_HEARTBEAT_S = 0.01


async def spawn_worker_process(
    db: TestDatabase,
    *,
    worker_id: str,
    failpoints: str | None = None,
    extra_env: dict[str, str] | None = None,
) -> asyncio.subprocess.Process:
    """Start one worker subprocess (tests.faults.worker_entry) and return it without waiting.

    It sees the test database's clock as it is now. The test moves the clock with advance_time
    after the process has died; the subprocess never moves it. `extra_env` is merged last, so a
    test can set AW_MODE or SHUTDOWN_GRACE_S."""
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in ("FAILPOINTS", "DATABASE_URL", "AW_FAKE_NOW", "AW_WORKER_ID", "AW_MODE")
    }
    env.update(
        DATABASE_URL=db.owner_url,
        AW_FAKE_NOW=db.clock.now().isoformat(),
        AW_WORKER_ID=worker_id,
        AW_HEARTBEAT_INTERVAL_S=str(SUBPROCESS_HEARTBEAT_S),
        SECRET_KEYS=DEV_SECRET_KEYS,
    )
    if failpoints is not None:
        env["FAILPOINTS"] = failpoints
    env.update(extra_env or {})
    return await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "tests.faults.worker_entry",
        cwd=REPO_ROOT,
        env=env,
    )


async def run_worker_process(db: TestDatabase, *, worker_id: str, failpoints: str | None) -> int:
    """Run one worker subprocess to completion and return its exit code (-9 when it was killed)."""
    process = await spawn_worker_process(db, worker_id=worker_id, failpoints=failpoints)
    return await asyncio.wait_for(process.wait(), WORKER_TIMEOUT_S)


async def settle_after_kill(db: TestDatabase, timeout_s: float = 10.0) -> None:
    """Wait until no connection to the test database sits in an open transaction.

    A SIGKILLed worker leaves its transaction open until the server notices the closed socket and
    rolls it back. A claim that ran before that would skip the Step's locked row, so the test
    waits for the rollback first. This polls for a condition; it asserts nothing about timing."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    query = text(
        "SELECT count(*) FROM pg_stat_activity "
        "WHERE datname = current_database() AND pid <> pg_backend_pid() "
        "AND state LIKE 'idle in transaction%'"
    )
    while True:
        async with db.owner_engine.connect() as conn:
            open_transactions = (await conn.execute(query)).scalar_one()
        if open_transactions == 0:
            return
        if loop.time() > deadline:
            raise AssertionError(
                f"{open_transactions} transaction(s) of killed workers stayed open"
            )
        await asyncio.sleep(0.02)


async def get_run(client: AsyncClient, run_id: str) -> dict[str, Any]:
    response = await client.get(f"{RUNS}/{run_id}")
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


async def steps_by_key(client: AsyncClient, run_id: str) -> dict[str, dict[str, Any]]:
    response = await client.get(f"{RUNS}/{run_id}/steps")
    assert response.status_code == 200, response.text
    return {step["node_key"]: step for step in response.json()["items"]}


async def attempt_outcomes(client: AsyncClient, run_id: str, step_id: str) -> list[str | None]:
    response = await client.get(f"{RUNS}/{run_id}/steps/{step_id}/attempts")
    assert response.status_code == 200, response.text
    outcomes: list[str | None] = [item["outcome"] for item in response.json()["items"]]
    return outcomes


async def succeeded_events(client: AsyncClient, run_id: str) -> dict[str, int]:
    """How many times each Node's Step was reported `succeeded` on the Run's timeline."""
    counts: dict[str, int] = {}
    after = 0
    while True:
        response = await client.get(f"{RUNS}/{run_id}/events", params={"after": after})
        assert response.status_code == 200, response.text
        page = response.json()
        for event in page["items"]:
            if event["kind"] == "step_status" and event["data"].get("status") == "succeeded":
                counts[event["node_key"]] = counts.get(event["node_key"], 0) + 1
        if page["next_cursor"] is None:
            return counts
        after = int(page["next_cursor"])
