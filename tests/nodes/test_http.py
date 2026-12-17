"""The HTTP Node, driven through the API and `run_until_idle` against the scripted external server.

Every request goes through the real guard with the test policy: the scripted server's loopback
port is the only address allowed, and DNS is the fake resolver (tests/harness/http_server.py).
"""

import json
import uuid
from datetime import timedelta
from typing import Any

import pytest
import pytest_asyncio
from httpx import AsyncClient

from autoworkflows.nodes.http import HttpConfig, HttpNode
from autoworkflows.nodes.sdk import (
    HttpResponse,
    OutboundBlocked,
    OutboundTransportError,
    StepContext,
)
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.http_server import SCRIPTED_HOST, FakeResolver, Reply, ScriptedHttpServer
from tests.harness.workflows import edge, graph, node, publish_workflow

WORKFLOWS = "/api/v1/workflows"
MAX_BYTES = 5 * 1024 * 1024


@pytest_asyncio.fixture(loop_scope="function")
async def editor(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def _run_http(
    client: AsyncClient,
    engine_harness: EngineHarness,
    *,
    retry: dict[str, Any] | None = None,
    **config: Any,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Publish a one-node Workflow with an HTTP Node, run it, and return (run, its Step). `retry`
    overrides the Node's retry policy; without it the Node's default applies."""
    fetch = node("fetch", "http", **config)
    if retry is not None:
        fetch["retry"] = retry
    workflow_id = await publish_workflow(client, graph([fetch]))
    run_id = await _start(client, workflow_id)
    await engine_harness.run_until_idle()
    return await _run_and_step(client, run_id, "fetch")


async def _start(client: AsyncClient, workflow_id: str) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _run_and_step(
    client: AsyncClient, run_id: str, node_key: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    run = (await client.get(f"/api/v1/runs/{run_id}")).json()
    steps = (await client.get(f"/api/v1/runs/{run_id}/steps")).json()["items"]
    step = next(item for item in steps if item["node_key"] == node_key)
    return run, step


def _json_body(request_body: bytes) -> Any:
    return json.loads(request_body.decode())


# ---- request and response -------------------------------------------------------------------


async def test_get_returns_the_parsed_json_body_and_status(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/users/1", Reply.json({"name": "Ada", "tags": ["x"]}))

    run, step = await _run_http(editor, engine_harness, url=scripted_http.url("/users/1"))

    assert run["status"] == "succeeded"
    assert step["status"] == "succeeded"
    assert step["output"]["status"] == 200
    assert step["output"]["body"] == {"name": "Ada", "tags": ["x"]}
    assert step["output"]["headers"]["content-type"] == "application/json"
    assert [r.method for r in scripted_http.requests("/users/1")] == ["GET"]


async def test_non_json_bodies_come_back_as_text(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/plain", Reply.text("hello"))
    scripted_http.script(
        "/bad-json", Reply(headers={"Content-Type": "application/json"}, body=b"{")
    )

    _, plain = await _run_http(editor, engine_harness, url=scripted_http.url("/plain"))
    _, broken = await _run_http(editor, engine_harness, url=scripted_http.url("/bad-json"))

    assert plain["output"]["body"] == "hello"
    assert broken["output"]["body"] == "{"


async def test_post_sends_json_with_headers_and_the_server_records_them(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/orders", Reply.json({"id": 7}, status=201))

    run, step = await _run_http(
        editor,
        engine_harness,
        method="POST",
        url=scripted_http.url("/orders"),
        headers={"X-Api-Key": "k-1"},
        body={"sku": "A-1", "qty": 2},
    )

    assert run["status"] == "succeeded"
    assert step["output"]["status"] == 201
    assert step["output"]["body"] == {"id": 7}
    [recorded] = scripted_http.requests("/orders")
    assert recorded.method == "POST"
    assert recorded.headers["x-api-key"] == "k-1"
    assert recorded.headers["content-type"] == "application/json"
    assert _json_body(recorded.body) == {"sku": "A-1", "qty": 2}


async def test_a_string_body_is_sent_as_it_is_without_a_json_content_type(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/text", Reply.text("ok"))

    await _run_http(
        editor, engine_harness, method="PUT", url=scripted_http.url("/text"), body="raw=1"
    )

    [recorded] = scripted_http.requests("/text")
    assert recorded.body == b"raw=1"
    assert "content-type" not in recorded.headers


async def test_the_caller_cannot_choose_the_host_header(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/host", Reply.text("ok"))

    await _run_http(
        editor,
        engine_harness,
        url=scripted_http.url("/host"),
        headers={"Host": "elsewhere.example"},
    )

    [recorded] = scripted_http.requests("/host")
    assert recorded.headers["host"] == f"{SCRIPTED_HOST}:{scripted_http.port}"


async def test_one_workers_cookies_are_never_sent_to_another_request(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    """The worker's client is shared by every Workspace, so a Set-Cookie must not be replayed."""
    scripted_http.script(
        "/set",
        Reply(headers={"Set-Cookie": "sid=s3cret; Path=/", "Content-Type": "text/plain"}),
    )
    scripted_http.script("/check", Reply.text("ok"))
    workflow_id = await publish_workflow(
        editor,
        graph(
            [
                node("set", "http", url=scripted_http.url("/set")),
                node("check", "http", url=scripted_http.url("/check")),
            ],
            [edge("e1", "set", "check")],
        ),
    )
    await _start(editor, workflow_id)
    await engine_harness.run_until_idle()

    [recorded] = scripted_http.requests("/check")
    assert "cookie" not in recorded.headers


# ---- select and fail_on_status --------------------------------------------------------------


async def test_select_reduces_the_output(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/item", Reply.json({"data": {"id": 9, "secret": "x"}}))

    run, step = await _run_http(
        editor,
        engine_harness,
        url=scripted_http.url("/item"),
        select="response.body.data.id",
    )

    assert run["status"] == "succeeded"
    assert step["output"] == 9


async def test_a_non_2xx_status_fails_the_step_by_default(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/missing", Reply.text("nope", status=404))

    run, step = await _run_http(editor, engine_harness, url=scripted_http.url("/missing"))

    assert run["status"] == "failed"
    assert run["failure_reason"] == "step_failed"
    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "http_404"
    assert step["error"]["message"] == f"HTTP 404 from {SCRIPTED_HOST}"


async def test_fail_on_status_false_succeeds_with_the_status_in_the_output(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/missing", Reply.text("nope", status=404))

    run, step = await _run_http(
        editor,
        engine_harness,
        url=scripted_http.url("/missing"),
        fail_on_status=False,
    )

    assert run["status"] == "succeeded"
    assert step["output"]["status"] == 404
    assert step["output"]["body"] == "nope"


async def test_a_server_error_that_stays_down_fails_with_its_status_class(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    """A 503 is retried; with one Attempt allowed it is the final failure (retries: see
    tests/nodes/test_http_classification.py)."""
    scripted_http.script("/down", Reply.text("down", status=503))

    _, step = await _run_http(
        editor,
        engine_harness,
        retry={"max_attempts": 1, "base_delay_s": 2, "max_delay_s": 300},
        url=scripted_http.url("/down"),
    )

    assert step["error"]["error_class"] == "http_503"


# ---- redirects ------------------------------------------------------------------------------


async def test_a_redirect_chain_of_three_is_followed(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/r1", Reply.redirect("/r2"))
    scripted_http.script("/r2", Reply.redirect("/r3"))
    scripted_http.script("/r3", Reply.redirect(scripted_http.url("/final")))
    scripted_http.script("/final", Reply.json({"done": True}))

    run, step = await _run_http(editor, engine_harness, url=scripted_http.url("/r1"))

    assert run["status"] == "succeeded"
    assert step["output"]["body"] == {"done": True}
    for path in ("/r1", "/r2", "/r3", "/final"):
        assert len(scripted_http.requests(path)) == 1, path


async def test_six_redirects_fail_with_too_many_redirects(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    for index in range(7):
        scripted_http.script(f"/h{index}", Reply.redirect(f"/h{index + 1}"))

    run, step = await _run_http(editor, engine_harness, url=scripted_http.url("/h0"))

    assert run["status"] == "failed"
    assert step["error"]["error_class"] == "too_many_redirects"
    assert len(scripted_http.requests("/h5")) == 1
    assert scripted_http.requests("/h6") == []


async def test_a_redirect_to_the_metadata_address_is_blocked_before_connecting(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script(
        "/to-metadata",
        Reply.redirect("http://169.254.169.254/latest/meta-data"),
    )

    run, step = await _run_http(editor, engine_harness, url=scripted_http.url("/to-metadata"))

    assert run["status"] == "failed"
    assert step["error"]["error_class"] == "ssrf_blocked"
    assert [r.path for r in scripted_http.requests()] == ["/to-metadata"]


async def test_a_redirect_to_a_name_resolving_to_metadata_is_blocked(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    fake_dns: FakeResolver,
) -> None:
    scripted_http.script("/to-name", Reply.redirect("http://metadata.test/latest/meta-data"))

    _, step = await _run_http(editor, engine_harness, url=scripted_http.url("/to-name"))

    assert step["error"]["error_class"] == "ssrf_blocked"
    assert "metadata.test" in fake_dns.lookups
    assert [r.path for r in scripted_http.requests()] == ["/to-name"]


async def test_a_cross_origin_redirect_drops_authorization_and_a_same_origin_one_keeps_it(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    other_origin = f"http://127.0.0.1:{scripted_http.port}/landed"
    scripted_http.script("/cross", Reply.redirect(other_origin))
    scripted_http.script("/landed", Reply.text("ok"))
    scripted_http.script("/same", Reply.redirect("/landed2"))
    scripted_http.script("/landed2", Reply.text("ok"))
    headers = {"Authorization": "Bearer t0k"}

    await _run_http(editor, engine_harness, url=scripted_http.url("/cross"), headers=headers)
    await _run_http(editor, engine_harness, url=scripted_http.url("/same"), headers=headers)

    [cross] = scripted_http.requests("/landed")
    [same] = scripted_http.requests("/landed2")
    assert "authorization" not in cross.headers
    assert same.headers["authorization"] == "Bearer t0k"


async def test_303_turns_a_post_into_a_bodiless_get(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/submit", Reply.redirect("/done", status=303))
    scripted_http.script("/done", Reply.text("ok"))

    run, _ = await _run_http(
        editor,
        engine_harness,
        method="POST",
        url=scripted_http.url("/submit"),
        body={"a": 1},
    )

    assert run["status"] == "succeeded"
    [done] = scripted_http.requests("/done")
    assert done.method == "GET"
    assert done.body == b""


# ---- guard refusals -------------------------------------------------------------------------


async def test_a_name_resolving_to_a_private_address_is_blocked(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    fake_dns: FakeResolver,
) -> None:
    run, step = await _run_http(editor, engine_harness, url="http://private.test/")

    assert run["status"] == "failed"
    assert step["error"]["error_class"] == "ssrf_blocked"
    assert fake_dns.lookups == ["private.test"]


async def test_a_public_name_on_port_8080_is_blocked(
    editor: AsyncClient, engine_harness: EngineHarness
) -> None:
    _, step = await _run_http(editor, engine_harness, url="http://public.test:8080/")

    assert step["error"]["error_class"] == "ssrf_blocked"


async def test_an_ftp_url_is_blocked(editor: AsyncClient, engine_harness: EngineHarness) -> None:
    _, step = await _run_http(editor, engine_harness, url="ftp://public.test/file")

    assert step["error"]["error_class"] == "ssrf_blocked"


async def test_an_unknown_name_fails_with_nxdomain(
    editor: AsyncClient, engine_harness: EngineHarness
) -> None:
    _, step = await _run_http(editor, engine_harness, url="http://nowhere.test/")

    assert step["error"]["error_class"] == "dns_nxdomain"


async def test_a_dropped_connection_fails_as_connect_reset(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/drop", Reply.drop())

    run, step = await _run_http(
        editor,
        engine_harness,
        retry={"max_attempts": 1, "base_delay_s": 2, "max_delay_s": 300},
        url=scripted_http.url("/drop"),
    )

    assert run["status"] == "failed"
    assert step["error"]["error_class"] == "connect_reset"


# ---- data limits ----------------------------------------------------------------------------


@pytest.mark.parametrize("chunked", [False, True], ids=["declared-length", "streamed"])
async def test_a_response_over_5_mb_fails_with_response_too_large(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
    chunked: bool,
) -> None:
    """The streamed variant has no Content-Length, so only the byte count can stop it."""
    scripted_http.script(
        "/big",
        Reply(headers={"Content-Type": "text/plain"}, body=b"x" * (MAX_BYTES + 1), chunked=chunked),
    )

    run, step = await _run_http(editor, engine_harness, url=scripted_http.url("/big"))

    assert run["status"] == "failed"
    assert step["error"]["error_class"] == "response_too_large"


async def test_select_is_applied_before_the_output_limit(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    """A 300 KB response is over the 256 KB output limit unless select reduces it first."""
    big = {"big": "x" * (300 * 1024), "small": 1}
    scripted_http.script("/large", Reply.json(big))

    _, whole = await _run_http(editor, engine_harness, url=scripted_http.url("/large"))
    _, reduced = await _run_http(
        editor,
        engine_harness,
        url=scripted_http.url("/large"),
        select="response.body.small",
    )

    assert whole["error"]["error_class"] == "output_too_large"
    assert reduced["status"] == "succeeded"
    assert reduced["output"] == 1


# ---- executor contract (retry classification) -----------------------------------------------


class _StubHttp:
    """An HttpClientPort that returns or raises what one test chooses."""

    def __init__(self, outcome: HttpResponse | Exception) -> None:
        self._outcome = outcome

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Any,
        content: bytes | None,
        timeout_s: float,
    ) -> HttpResponse:
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return self._outcome


def _context(http: Any) -> StepContext:
    async def evaluate(expr: str) -> Any:
        raise AssertionError("no expression in this test")

    return StepContext(
        run_id=uuid.uuid4(),
        step_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        node_key="fetch",
        attempt=1,
        idempotency_key="k",
        trigger=None,
        steps={},
        evaluate=evaluate,
        http=http,
    )


@pytest.fixture
def stub_result() -> Any:
    """Runs the executor against a stub port and returns the Fail or Complete it gives."""

    async def run(outcome: HttpResponse | Exception, **config: Any) -> Any:
        ctx = _context(_StubHttp(outcome))
        return await HttpNode().execute(ctx, HttpConfig(url="http://api.test/", **config))

    return run


def _response(status: int) -> HttpResponse:
    return HttpResponse(status=status, headers={}, body=b"", url="http://api.test/")


@pytest.mark.parametrize("status", [408, 425, 429, 500, 502, 503, 504, 599])
async def test_transient_statuses_are_marked_retryable(stub_result: Any, status: int) -> None:
    result = await stub_result(_response(status))
    assert result.error_class == f"http_{status}"
    assert result.retryable is True


@pytest.mark.parametrize("status", [400, 401, 403, 404, 410, 422, 501, 505])
async def test_permanent_statuses_are_not_retryable(stub_result: Any, status: int) -> None:
    result = await stub_result(_response(status))
    assert result.retryable is False


@pytest.mark.parametrize(
    ("kind", "retryable"),
    [
        ("connect_refused", True),
        ("connect_reset", True),
        ("connect_timeout", True),
        ("read_timeout", True),
        ("dns_failure", True),
        ("dns_nxdomain", False),
        ("tls_invalid", False),
    ],
)
async def test_transport_error_retryability(stub_result: Any, kind: str, retryable: bool) -> None:
    result = await stub_result(OutboundTransportError(kind, "boom"))
    assert result.error_class == kind
    assert result.retryable is retryable


async def test_guard_refusals_are_never_retryable(stub_result: Any) -> None:
    result = await stub_result(OutboundBlocked("ssrf_blocked", "nope"))
    assert result.error_class == "ssrf_blocked"
    assert result.retryable is False


async def test_select_may_only_read_the_response(
    editor: AsyncClient, scripted_http: ScriptedHttpServer
) -> None:
    """select runs over {"response": ...}. A reference to anything else would be undefined at run
    time, so the saved draft carries the issue and cannot be published."""
    draft = graph([node("fetch", "http", url=scripted_http.url("/x"), select="trigger.order")])

    saved = await editor.post(WORKFLOWS, json={"name": "Bad select", "draft": draft})

    assert saved.status_code == 201, saved.text
    [issue] = saved.json()["draft_issues"]
    assert issue["code"] == "template_unknown_root"
    assert issue["path"] == "/nodes/0/config/select"
    refused = await editor.post(f"{WORKFLOWS}/{saved.json()['id']}/publish")
    assert refused.status_code == 422
    assert [error["code"] for error in refused.json()["errors"]] == ["template_unknown_root"]


# ---- outbound rate limit: only where the Node asks for one --------------------------------------


async def _start_fetches(
    client: AsyncClient, url: str, count: int, **config: Any
) -> tuple[str, list[str]]:
    keys = [f"f{i:02d}" for i in range(count)]
    workflow_id = await publish_workflow(
        client, graph([node(key, "http", url=url, **config) for key in keys])
    )
    return await _start(client, workflow_id), keys


async def _statuses(client: AsyncClient, run_id: str) -> dict[str, str]:
    steps = (await client.get(f"/api/v1/runs/{run_id}/steps")).json()["items"]
    return {step["node_key"]: step["status"] for step in steps}


async def test_http_requests_are_not_rate_limited_unless_the_node_asks(
    editor: AsyncClient,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/free", Reply.json({"ok": True}))
    run_id, keys = await _start_fetches(editor, scripted_http.url("/free"), 40)

    await engine_harness.run_until_idle(500)

    assert set((await _statuses(editor, run_id)).values()) == {"succeeded"}
    assert len(scripted_http.requests("/free")) == len(keys)


async def test_rate_limit_per_min_defers_the_requests_over_it_until_the_minute_passes(
    editor: AsyncClient,
    db: TestDatabase,
    engine_harness: EngineHarness,
    scripted_http: ScriptedHttpServer,
) -> None:
    scripted_http.script("/limited", Reply.json({"ok": True}))
    run_id, keys = await _start_fetches(
        editor, scripted_http.url("/limited"), 5, rate_limit_per_min=3
    )

    await engine_harness.run_until_idle()

    statuses = await _statuses(editor, run_id)
    assert list(statuses.values()).count("succeeded") == 3
    assert list(statuses.values()).count("queued") == 2
    assert len(scripted_http.requests("/limited")) == 3

    db.advance_time(timedelta(seconds=60))
    await engine_harness.run_until_idle()

    assert set((await _statuses(editor, run_id)).values()) == {"succeeded"}
    assert len(scripted_http.requests("/limited")) == len(keys)
