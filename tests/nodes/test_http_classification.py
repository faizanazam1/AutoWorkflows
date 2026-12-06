"""The retry classification table (spec "Retries and error classification"), row by row, against
the scripted HTTP server, through the engine.

Each case is one HTTP Node run to its end. Retryable failures use the Node's default policy (4
Attempts) unless a case says otherwise, and time moves past each backoff cap with db.advance_time.
Fatal failures stop after one Attempt. The attempts API shows every Attempt's outcome.

Not covered here: connect_timeout. The guard's overall timeout wraps every connection attempt, so
a slow connect is reported as read_timeout. Both are retryable, and read_timeout is what the
tests see.
"""

from datetime import datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient

from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import SCRIPTED_HOST, FakeResolver, Reply, ScriptedHttpServer
from tests.harness.workflows import graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
MAX_ROUNDS = 20

RETRYABLE_STATUSES = [408, 425, 429, 500, 502, 503, 504, 599]
FATAL_STATUSES = [400, 401, 403, 404, 410, 422, 501, 505]
FOUR_ATTEMPTS = ["retry_scheduled", "retry_scheduled", "retry_scheduled", "failed"]


@pytest_asyncio.fixture(loop_scope="function")
async def editor(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def _run_to_end(
    client: AsyncClient,
    harness: EngineHarness,
    db: TestDatabase,
    *,
    retry: dict[str, Any] | None = None,
    **config: Any,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Run one HTTP Node until its Run is terminal. Returns (run, its Step, its Attempts)."""
    fetch = node("fetch", "http", **config)
    if retry is not None:
        fetch["retry"] = retry
    workflow_id = await publish_workflow(client, graph([fetch]))
    started = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]
    for _ in range(MAX_ROUNDS):
        await harness.run_until_idle()
        run = (await client.get(f"{RUNS}/{run_id}")).json()
        if run["status"] != "running":
            break
        db.advance_time(timedelta(minutes=5))
    steps = (await client.get(f"{RUNS}/{run_id}/steps")).json()["items"]
    step = steps[0]
    attempts = (await client.get(f"{RUNS}/{run_id}/steps/{step['id']}/attempts")).json()["items"]
    return run, step, attempts


def _outcomes(attempts: list[dict[str, Any]]) -> list[str | None]:
    return [attempt["outcome"] for attempt in attempts]


def _seconds_between(earlier: str, later: str) -> float:
    return (datetime.fromisoformat(later) - datetime.fromisoformat(earlier)).total_seconds()


# ---- retryable rows: four Attempts, then the failure is final ---------------------------------


@pytest.mark.parametrize("status", RETRYABLE_STATUSES)
async def test_a_transient_status_is_retried_until_the_attempts_run_out(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
    status: int,
) -> None:
    scripted_http.script("/s", Reply.text("x", status=status))

    run, step, attempts = await _run_to_end(editor, engine_harness, db, url=scripted_http.url("/s"))

    assert run["status"] == "failed"
    assert step["error"]["error_class"] == f"http_{status}"
    assert _outcomes(attempts) == FOUR_ATTEMPTS


async def test_a_connection_refused_is_retried(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
) -> None:
    _, step, attempts = await _run_to_end(
        editor, engine_harness, db, url=scripted_http.refused_url("/")
    )

    assert step["error"]["error_class"] == "connect_refused"
    assert _outcomes(attempts) == FOUR_ATTEMPTS


async def test_a_connection_reset_is_retried(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/drop", Reply.drop())

    _, step, attempts = await _run_to_end(
        editor, engine_harness, db, url=scripted_http.url("/drop")
    )

    assert step["error"]["error_class"] == "connect_reset"
    assert _outcomes(attempts) == FOUR_ATTEMPTS


async def test_a_read_timeout_is_retried(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
) -> None:
    """The server answers after 2 s and the request allows 1 s, so the read times out. The wait
    is real time: the guard's timeout is a wall-clock asyncio timeout, not the database clock."""
    scripted_http.script("/slow", Reply(body=b"late", delay_s=2.0))

    _, step, attempts = await _run_to_end(
        editor,
        engine_harness,
        db,
        retry={"max_attempts": 2, "base_delay_s": 2, "max_delay_s": 300},
        url=scripted_http.url("/slow"),
        timeout_s=1,
    )

    assert step["error"]["error_class"] == "read_timeout"
    assert _outcomes(attempts) == ["retry_scheduled", "failed"]


async def test_a_dns_server_failure_is_retried(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    fake_dns: FakeResolver,
) -> None:
    _, step, attempts = await _run_to_end(editor, engine_harness, db, url="http://unstable.test/")

    assert step["error"]["error_class"] == "dns_failure"
    assert _outcomes(attempts) == FOUR_ATTEMPTS
    assert fake_dns.lookups.count("unstable.test") == 4


# ---- fatal rows: one Attempt, then the failure is final --------------------------------------


@pytest.mark.parametrize("status", FATAL_STATUSES)
async def test_a_permanent_status_fails_at_once(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
    status: int,
) -> None:
    scripted_http.script("/p", Reply.text("no", status=status))

    run, step, attempts = await _run_to_end(editor, engine_harness, db, url=scripted_http.url("/p"))

    assert run["status"] == "failed"
    assert step["error"]["error_class"] == f"http_{status}"
    assert _outcomes(attempts) == ["failed"]
    assert len(scripted_http.requests("/p")) == 1


async def test_an_unknown_name_is_nxdomain_and_fails_at_once(
    editor: AsyncClient, engine_harness: EngineHarness, db: TestDatabase
) -> None:
    _, step, attempts = await _run_to_end(editor, engine_harness, db, url="http://nowhere.test/")

    assert step["error"]["error_class"] == "dns_nxdomain"
    assert _outcomes(attempts) == ["failed"]


async def test_an_invalid_certificate_fails_at_once(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
) -> None:
    """The scripted TLS listener presents a self-signed certificate that no client trusts."""
    _, step, attempts = await _run_to_end(
        editor, engine_harness, db, url=scripted_http.tls_url("/secure")
    )

    assert step["error"]["error_class"] == "tls_invalid"
    assert _outcomes(attempts) == ["failed"]
    assert scripted_http.requests("/secure") == []


async def test_more_than_five_redirects_fails_at_once(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
) -> None:
    for index in range(7):
        scripted_http.script(f"/h{index}", Reply.redirect(f"/h{index + 1}"))

    _, step, attempts = await _run_to_end(editor, engine_harness, db, url=scripted_http.url("/h0"))

    assert step["error"]["error_class"] == "too_many_redirects"
    assert _outcomes(attempts) == ["failed"]


async def test_a_guard_refusal_fails_at_once(
    editor: AsyncClient, engine_harness: EngineHarness, db: TestDatabase
) -> None:
    _, step, attempts = await _run_to_end(editor, engine_harness, db, url="http://private.test/")

    assert step["error"]["error_class"] == "ssrf_blocked"
    assert _outcomes(attempts) == ["failed"]


async def test_a_response_over_the_size_limit_fails_at_once(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/big", Reply(body=b"x" * (5 * 1024 * 1024 + 1)))

    _, step, attempts = await _run_to_end(editor, engine_harness, db, url=scripted_http.url("/big"))

    assert step["error"]["error_class"] == "response_too_large"
    assert _outcomes(attempts) == ["failed"]


# ---- transient then success -------------------------------------------------------------------


async def test_a_transient_failure_then_a_success_completes_the_run(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/flaky", Reply.text("busy", status=503), Reply.json({"ok": True}))

    run, step, attempts = await _run_to_end(
        editor, engine_harness, db, url=scripted_http.url("/flaky")
    )

    assert run["status"] == "succeeded"
    assert step["output"]["body"] == {"ok": True}
    assert _outcomes(attempts) == ["retry_scheduled", "succeeded"]
    assert attempts[0]["error_class"] == "http_503"
    assert attempts[0]["message"] == f"HTTP 503 from {SCRIPTED_HOST}"
    assert attempts[1]["finished_at"] is not None


# ---- Retry-After ------------------------------------------------------------------------------


async def test_retry_after_is_honoured_when_it_is_longer_than_the_backoff(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
) -> None:
    """The backoff after the first Attempt is at most 2 s, so Retry-After: 30 is the delay."""
    scripted_http.script(
        "/limited",
        Reply(status=429, headers={"Retry-After": "30"}, body=b"slow down"),
        Reply.json({"ok": True}),
    )
    workflow_id = await publish_workflow(
        editor, graph([node("fetch", "http", url=scripted_http.url("/limited"))])
    )
    run_id = (await editor.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})).json()["id"]

    await engine_harness.run_until_idle()
    db.advance_time(timedelta(seconds=29))
    assert await engine_harness.run_until_idle() == 0
    db.advance_time(timedelta(seconds=1))
    assert await engine_harness.run_until_idle() == 1

    step_id = (await editor.get(f"{RUNS}/{run_id}/steps")).json()["items"][0]["id"]
    attempts = (await editor.get(f"{RUNS}/{run_id}/steps/{step_id}/attempts")).json()["items"]
    assert _outcomes(attempts) == ["retry_scheduled", "succeeded"]
    first, second = (attempt["started_at"] for attempt in attempts)
    assert _seconds_between(first, second) == 30


@pytest.mark.parametrize(
    ("retry_after", "outcome"),
    [("900", "retry_scheduled"), ("901", "failed")],
    ids=["at-the-limit", "over-the-limit"],
)
async def test_retry_after_over_fifteen_minutes_fails_as_rate_limited_too_long(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
    retry_after: str,
    outcome: str,
) -> None:
    scripted_http.script(
        "/quota", Reply(status=429, headers={"Retry-After": retry_after}, body=b"no")
    )

    run, step, attempts = await _run_to_end(
        editor,
        engine_harness,
        db,
        retry={"max_attempts": 2, "base_delay_s": 2, "max_delay_s": 300},
        url=scripted_http.url("/quota"),
    )

    if outcome == "failed":
        assert step["error"]["error_class"] == "rate_limited_too_long"
        assert _outcomes(attempts) == ["failed"]
        assert run["status"] == "failed"
    else:
        assert step["error"]["error_class"] == "http_429"
        assert _outcomes(attempts) == ["retry_scheduled", "failed"]


async def test_retry_after_on_a_permanent_status_is_ignored(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
) -> None:
    """Retry-After only applies to a failure that may be retried. A 404 fails at once."""
    scripted_http.script("/gone", Reply(status=404, headers={"Retry-After": "30"}, body=b"no"))

    run, step, attempts = await _run_to_end(
        editor, engine_harness, db, url=scripted_http.url("/gone")
    )

    assert step["error"]["error_class"] == "http_404"
    assert _outcomes(attempts) == ["failed"]


async def test_a_retry_after_given_as_a_date_is_ignored_and_the_backoff_applies(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    db: TestDatabase,
    scripted_http: ScriptedHttpServer,
) -> None:
    """An HTTP-date needs the current time, which executors do not have. It is treated as absent,
    so the next Attempt is due within the first backoff cap of 2 s, not at the date."""
    scripted_http.script(
        "/dated",
        Reply(
            status=503,
            headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"},
            body=b"busy",
        ),
        Reply.json({"ok": True}),
    )
    workflow_id = await publish_workflow(
        editor, graph([node("fetch", "http", url=scripted_http.url("/dated"))])
    )
    await editor.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})

    await engine_harness.run_until_idle()
    db.advance_time(timedelta(seconds=2))

    assert await engine_harness.run_until_idle() == 1
