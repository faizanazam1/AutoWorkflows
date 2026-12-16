"""Webhook intake rate (ticket 57): accepted requests per second, and p50/p95 latency.

Two scenarios, both with 1000 POSTs of distinct payloads and distinct Idempotency-Keys, from 32
concurrent clients, in process against the ASGI app (no HTTP server in the path):

  A. One webhook Trigger takes all 1000 POSTs, as the ticket asks. Each Trigger has a token bucket
     of 60 deliveries, refilled at one a second (triggers/webhook.py), so most of these are
     refused with 429. The accepted rate is therefore the bucket's, not the intake path's.
  B. The same 1000 POSTs spread over 100 Triggers (10 each, under each bucket). This measures the
     intake path itself. It then checks idempotency: identical retries answer 200 with the same
     Run, and a retry with another body answers 409.

Every accepted request must create exactly one Run, and refused requests none.
"""

import asyncio
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.harness.auth import AsWorkspace
from tests.harness.workflows import graph, node, publish_workflow
from tests.load.support import create_workspaces, percentile, report

pytestmark = pytest.mark.load

POSTS = 1000
CLIENTS = 32
TRIGGERS = 100
RETRIES = 200
MISMATCHED = 20
WORKFLOWS = "/api/v1/workflows"


@dataclass(frozen=True)
class Delivery:
    path: str
    key: str
    body: dict[str, Any]


@dataclass(frozen=True)
class Sent:
    delivery: Delivery
    status: int
    run_id: str | None
    latency_s: float


async def _live_webhook(editor: AsyncClient, name: str) -> str:
    """A published, enabled Workflow with one webhook Trigger. Returns the Trigger's path."""
    workflow_id = await publish_workflow(editor, graph([node("e", "test.echo")]), name=name)
    enabled = await editor.post(f"{WORKFLOWS}/{workflow_id}/enable")
    assert enabled.status_code == 200, enabled.text
    created = await editor.post(
        f"{WORKFLOWS}/{workflow_id}/triggers", json={"kind": "webhook", "config": {}}
    )
    assert created.status_code == 201, created.text
    path: str = urlsplit(created.json()["url"]).path
    return path


async def _send_all(client: AsyncClient, deliveries: list[Delivery]) -> tuple[list[Sent], float]:
    """Send every delivery from CLIENTS concurrent senders. Returns the results in order, and the
    wall time from the first send to the last answer."""
    gate = asyncio.Semaphore(CLIENTS)

    async def one(delivery: Delivery) -> Sent:
        async with gate:
            started = time.perf_counter()
            response = await client.post(
                delivery.path, json=delivery.body, headers={"Idempotency-Key": delivery.key}
            )
            latency = time.perf_counter() - started
        run_id = response.json().get("run_id") if response.status_code in (200, 202) else None
        return Sent(delivery, response.status_code, run_id, latency)

    started = time.perf_counter()
    results = await asyncio.gather(*(one(delivery) for delivery in deliveries))
    return list(results), time.perf_counter() - started


async def _runs_of(owner: AsyncEngine, workflow_paths: list[str]) -> tuple[int, int]:
    """(Runs, distinct idempotency keys) of the Workflows behind these Trigger paths."""
    tokens = [path.rsplit("/", 1)[1] for path in workflow_paths]
    async with owner.connect() as conn:
        runs, keys = (
            await conn.execute(
                text(
                    "SELECT count(*), count(DISTINCT r.idempotency_key) FROM runs r "
                    "JOIN triggers t ON t.workflow_id = r.workflow_id "
                    "WHERE t.webhook_token = ANY(:tokens)"
                ),
                {"tokens": tokens},
            )
        ).one()
    return int(runs), int(keys)


def _latencies(sent: list[Sent], status: int) -> list[float]:
    return [item.latency_s for item in sent if item.status == status]


async def test_one_trigger_takes_a_thousand_posts(
    load_owner: AsyncEngine,
    load_app: FastAPI,
    load_as_workspace: AsWorkspace,
) -> None:
    ws_id = (await create_workspaces(load_owner, 1, prefix="Single"))[0]
    editor = await load_as_workspace(ws_id, "editor")
    path = await _live_webhook(editor, "Single trigger")
    deliveries = [Delivery(path, f"a-{n}", {"n": n}) for n in range(POSTS)]

    async with AsyncClient(
        transport=ASGITransport(app=load_app), base_url="http://localhost"
    ) as intake:
        sent, wall_s = await _send_all(intake, deliveries)

    statuses = Counter(item.status for item in sent)
    assert set(statuses) <= {202, 429}, statuses
    accepted = [item for item in sent if item.status == 202]
    assert accepted, "the first deliveries of a fresh bucket must be accepted"
    assert len({item.run_id for item in accepted}) == len(accepted)
    runs, keys = await _runs_of(load_owner, [path])
    assert (runs, keys) == (len(accepted), len(accepted))

    accepted_latency = _latencies(sent, 202)
    refused_latency = _latencies(sent, 429)
    report(
        "intake one trigger (1000 POSTs, 32 clients)",
        posts=POSTS,
        accepted=len(accepted),
        refused_429=statuses[429],
        wall_s=wall_s,
        accepted_per_s=len(accepted) / wall_s,
        p50_202_ms=1000 * percentile(accepted_latency, 50),
        p95_202_ms=1000 * percentile(accepted_latency, 95),
        p50_429_ms=1000 * percentile(refused_latency, 50) if refused_latency else 0.0,
        p95_429_ms=1000 * percentile(refused_latency, 95) if refused_latency else 0.0,
    )


async def test_a_thousand_posts_over_a_hundred_triggers_and_retries(
    load_owner: AsyncEngine,
    load_app: FastAPI,
    load_as_workspace: AsWorkspace,
) -> None:
    ws_id = (await create_workspaces(load_owner, 1, prefix="Spread"))[0]
    editor = await load_as_workspace(ws_id, "editor")
    paths = [await _live_webhook(editor, f"Spread {number}") for number in range(TRIGGERS)]
    deliveries = [Delivery(paths[n % TRIGGERS], f"b-{n}", {"n": n}) for n in range(POSTS)]

    async with AsyncClient(
        transport=ASGITransport(app=load_app), base_url="http://localhost"
    ) as intake:
        sent, wall_s = await _send_all(intake, deliveries)
        assert Counter(item.status for item in sent) == {202: POSTS}

        runs, keys = await _runs_of(load_owner, paths)
        assert (runs, keys) == (POSTS, POSTS), "each accepted delivery created exactly one Run"

        # Identical retries of the first RETRIES deliveries: 200, with the Run they created.
        retries = [item.delivery for item in sent[:RETRIES]]
        retried, _ = await _send_all(intake, retries)
        assert Counter(item.status for item in retried) == {200: RETRIES}
        assert [item.run_id for item in retried] == [item.run_id for item in sent[:RETRIES]]

        # The same key with another body: 409, and no Run.
        mismatched = [
            Delivery(item.delivery.path, item.delivery.key, {"n": -1}) for item in sent[:MISMATCHED]
        ]
        refused, _ = await _send_all(intake, mismatched)
        assert Counter(item.status for item in refused) == {409: MISMATCHED}

    assert await _runs_of(load_owner, paths) == (POSTS, POSTS)

    accepted_latency = _latencies(sent, 202)
    report(
        "intake spread over 100 triggers (1000 POSTs, 32 clients)",
        posts=POSTS,
        accepted=POSTS,
        wall_s=wall_s,
        accepted_per_s=POSTS / wall_s,
        p50_202_ms=1000 * percentile(accepted_latency, 50),
        p95_202_ms=1000 * percentile(accepted_latency, 95),
        retries_200=RETRIES,
        mismatched_409=MISMATCHED,
    )
