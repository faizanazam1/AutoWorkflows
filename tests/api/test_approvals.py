"""Approval Node and the approvals API (ticket 50, spec "Durable waits" and story 42-44).

An Approval Step suspends with no resume URL. An editor decides it through
POST /api/v1/approvals/{id}/decision, and the decision resumes the Step on the `approved` or
`rejected` port. The decision, the approver and any comment are recorded as a Run event and in
the audit log. Timeouts behave like the Wait Node: the Step fails as approval_timeout.

Driven through the HTTP API and run_until_idle only. Time moves through db.advance_time.
"""

import asyncio
from datetime import timedelta
from typing import Any

from httpx import AsyncClient

from tests.faults.support import get_run, steps_by_key
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node, publish_workflow

APPROVALS = "/api/v1/approvals"
RUNS = "/api/v1/runs"
AUDIT = "/api/v1/audit-log"


def _gate_graph(gate_config: dict[str, Any], *, error_edge: bool = False) -> dict[str, Any]:
    nodes = [
        node("gate", "approval", **gate_config),
        node("shipped", output="shipped"),
        node("cancelled_branch", output="rejected"),
    ]
    edges = [
        edge("e_ok", "gate", "shipped", port="approved"),
        edge("e_no", "gate", "cancelled_branch", port="rejected"),
    ]
    if error_edge:
        nodes.append(node("recover", output="recovered"))
        edges.append(edge("e_err", "gate", "recover", port="error"))
    return graph(nodes, edges)


async def _editor(
    workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace
) -> tuple[str, AsyncClient]:
    ws = await workspace_factory.create()
    return str(ws.id), await as_workspace(ws.id, "editor")


async def _start(client: AsyncClient, draft: dict[str, Any]) -> tuple[str, str]:
    """Publish the Draft, start a Run, and return (run_id, workflow_id)."""
    workflow_id = await publish_workflow(client, draft)
    response = await client.post(f"/api/v1/workflows/{workflow_id}/runs", json={})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id, workflow_id


async def _pending(client: AsyncClient, **params: Any) -> dict[str, Any]:
    response = await client.get(APPROVALS, params={"status": "pending", **params})
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def _only_approval_id(client: AsyncClient) -> str:
    items = (await _pending(client))["items"]
    assert len(items) == 1, items
    approval_id: str = items[0]["id"]
    return approval_id


async def _decide(
    client: AsyncClient, approval_id: str, decision: str = "approve", **extra: Any
) -> Any:
    return await client.post(
        f"{APPROVALS}/{approval_id}/decision", json={"decision": decision, **extra}
    )


# ---- waiting and the pending list ------------------------------------------------------------


async def test_an_approval_step_waits_and_is_listed_as_pending_with_its_rendered_message(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    draft = graph(
        [
            node("prep", output={"release": 7}),
            node("gate", "approval", message="Ship release {{ steps.prep.output.release }}?"),
        ],
        [edge("e_prep", "prep", "gate")],
    )
    run_id, workflow_id = await _start(client, draft)
    await engine_harness.run_until_idle()

    assert (await steps_by_key(client, run_id))["gate"]["status"] == "waiting"
    assert (await get_run(client, run_id))["status"] == "running"
    items = (await _pending(client))["items"]
    assert len(items) == 1
    item = items[0]
    assert item["run_id"] == run_id
    assert item["node_key"] == "gate"
    assert item["workflow_id"] == workflow_id
    assert item["workflow_name"] == "Tracer"
    assert item["message"] == "Ship release 7?"
    assert item["status"] == "pending"
    assert item["created_at"]


async def test_an_approval_without_a_timeout_waits_however_long(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    run_id, _ = await _start(client, _gate_graph({}))
    await engine_harness.run_until_idle()

    db.advance_time(timedelta(hours=2))
    await engine_harness.run_until_idle()

    assert (await steps_by_key(client, run_id))["gate"]["status"] == "waiting"
    assert len((await _pending(client))["items"]) == 1


async def test_pending_approvals_are_listed_newest_first_one_page_at_a_time(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    await _start(client, graph([node("a", "approval")]))
    await _start(client, graph([node("a", "approval")]))
    await engine_harness.run_until_idle()

    first_page = await _pending(client, limit=1)
    assert len(first_page["items"]) == 1
    assert first_page["next_cursor"] is not None
    second_page = await _pending(client, limit=1, cursor=first_page["next_cursor"])
    assert len(second_page["items"]) == 1
    assert second_page["next_cursor"] is None
    assert second_page["items"][0]["id"] < first_page["items"][0]["id"]


async def test_a_viewer_sees_pending_approvals_and_cannot_decide(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    editor = await as_workspace(ws.id, "editor")
    viewer = await as_workspace(ws.id, "viewer")
    run_id, _ = await _start(editor, _gate_graph({}))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(viewer)

    decided = await _decide(viewer, approval_id)

    assert decided.status_code == 403
    assert (await steps_by_key(editor, run_id))["gate"]["status"] == "waiting"


async def test_a_decision_on_another_workspaces_approval_is_not_found(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    await _start(client, _gate_graph({}))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(client)

    other = await workspace_factory.create()
    stranger = await as_workspace(other.id, "editor")
    decided = await _decide(stranger, approval_id)

    assert decided.status_code == 404
    assert len((await _pending(client))["items"]) == 1


# ---- deciding ----------------------------------------------------------------------------------


async def test_approve_resumes_the_step_on_the_approved_port(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    approver = ws.owner_user_id
    client = await as_workspace(ws.id, "editor", user_id=approver)
    run_id, _ = await _start(client, _gate_graph({}))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(client)

    response = await _decide(client, approval_id, "approve", comment="looks good")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["decision"] == "approved"
    assert body["comment"] == "looks good"
    assert body["decided_by"] == str(approver)
    assert body["decided_at"] is not None

    await engine_harness.run_until_idle()
    steps = await steps_by_key(client, run_id)
    assert steps["gate"]["status"] == "succeeded"
    assert steps["gate"]["emitted_port"] == "approved"
    assert steps["gate"]["output"]["decision"] == "approved"
    assert steps["shipped"]["status"] == "succeeded"
    assert steps["cancelled_branch"]["status"] == "skipped"
    assert (await get_run(client, run_id))["status"] == "succeeded"
    assert (await _pending(client))["items"] == []


async def test_reject_resumes_the_step_on_the_rejected_port(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    run_id, _ = await _start(client, _gate_graph({}))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(client)

    response = await _decide(client, approval_id, "reject")
    assert response.status_code == 200, response.text
    assert response.json()["decision"] == "rejected"

    await engine_harness.run_until_idle()
    steps = await steps_by_key(client, run_id)
    assert steps["gate"]["emitted_port"] == "rejected"
    assert steps["cancelled_branch"]["status"] == "succeeded"
    assert steps["shipped"]["status"] == "skipped"
    assert (await get_run(client, run_id))["status"] == "succeeded"


async def test_a_decision_is_recorded_as_a_run_event_with_approver_and_comment(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    run_id, _ = await _start(client, _gate_graph({}))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(client)
    await _decide(client, approval_id, "reject", comment="too risky")
    await engine_harness.run_until_idle()

    events = (await client.get(f"/api/v1/runs/{run_id}/events", params={"limit": "500"})).json()
    decisions = [
        item["data"]
        for item in events["items"]
        if item["kind"] == "log" and item["data"].get("decision") is not None
    ]
    assert len(decisions) == 1
    data = decisions[0]
    assert data["level"] == "info"
    assert data["decision"] == "rejected"
    assert data["comment"] == "too risky"
    assert data["approver"]
    assert "approval" in data["message"].lower()


async def test_a_decision_is_recorded_in_the_audit_log(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    ws = await workspace_factory.create()
    approver = ws.owner_user_id
    editor = await as_workspace(ws.id, "editor", user_id=approver)
    owner = await as_workspace(ws.id, "owner")
    await _start(editor, _gate_graph({}))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(editor)
    await _decide(editor, approval_id, "approve", comment="ok")

    entries = (await owner.get(AUDIT, params={"limit": "200"})).json()["items"]
    decided = [entry for entry in entries if entry["action"] == "approval.decided"]
    assert len(decided) == 1
    assert decided[0]["target_type"] == "approval"
    assert decided[0]["target_id"] == approval_id
    assert decided[0]["actor_user_id"] == str(approver)
    assert decided[0]["diff"]["comment"] == "ok"


async def test_a_second_decision_returns_409_approval_decided(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    await _start(client, _gate_graph({}))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(client)
    assert (await _decide(client, approval_id, "approve")).status_code == 200

    again = await _decide(client, approval_id, "reject")

    assert again.status_code == 409
    assert again.json()["code"] == "approval_decided"


async def test_two_decisions_at_once_leave_exactly_one_winner(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    run_id, _ = await _start(client, _gate_graph({}))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(client)

    first, second = await asyncio.gather(
        _decide(client, approval_id, "approve"),
        _decide(client, approval_id, "reject"),
    )

    assert sorted([first.status_code, second.status_code]) == [200, 409]
    loser = second if first.status_code == 200 else first
    assert loser.json()["code"] == "approval_decided"
    winner = first if first.status_code == 200 else second
    await engine_harness.run_until_idle()
    steps = await steps_by_key(client, run_id)
    assert steps["gate"]["output"]["decision"] == winner.json()["decision"]


async def test_a_comment_over_2000_characters_is_refused(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    await _start(client, _gate_graph({}))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(client)

    response = await _decide(client, approval_id, "approve", comment="x" * 2001)

    assert response.status_code == 422
    assert len((await _pending(client))["items"]) == 1


async def test_a_decision_must_be_approve_or_reject(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    await _start(client, _gate_graph({}))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(client)

    response = await _decide(client, approval_id, "maybe")

    assert response.status_code == 422


# ---- timeouts and cancellation -----------------------------------------------------------------


async def test_a_timeout_fails_the_approval_as_approval_timeout_and_takes_the_error_edge(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    run_id, _ = await _start(client, _gate_graph({"timeout_s": 60}, error_edge=True))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(client)

    db.advance_time(timedelta(seconds=59))
    await engine_harness.run_until_idle()
    assert (await steps_by_key(client, run_id))["gate"]["status"] == "waiting"

    db.advance_time(timedelta(seconds=1))
    await engine_harness.run_until_idle()

    steps = await steps_by_key(client, run_id)
    assert steps["gate"]["status"] == "failed"
    assert steps["gate"]["error"]["error_class"] == "approval_timeout"
    assert steps["gate"]["handled"] is True
    assert steps["recover"]["status"] == "succeeded"
    assert steps["shipped"]["status"] == "skipped"
    assert (await get_run(client, run_id))["status"] == "succeeded"
    assert (await _pending(client))["items"] == []

    late = await _decide(client, approval_id, "approve")
    assert late.status_code == 409
    assert late.json()["code"] == "approval_decided"


async def test_a_timeout_without_an_error_edge_fails_the_run(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    run_id, _ = await _start(client, _gate_graph({"timeout_s": 5}))
    await engine_harness.run_until_idle()

    db.advance_time(timedelta(seconds=5))
    await engine_harness.run_until_idle()

    steps = await steps_by_key(client, run_id)
    assert steps["gate"]["error"]["error_class"] == "approval_timeout"
    run = await get_run(client, run_id)
    assert run["status"] == "failed"
    assert run["failure_reason"] == "step_failed"


async def test_a_cancelled_run_drops_its_approval_from_the_pending_list(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    run_id, _ = await _start(client, _gate_graph({}))
    await engine_harness.run_until_idle()
    approval_id = await _only_approval_id(client)

    cancelled = await client.post(f"{RUNS}/{run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text

    assert (await _pending(client))["items"] == []
    late = await _decide(client, approval_id, "approve")
    assert late.status_code == 409
    assert late.json()["code"] == "approval_closed"


# ---- publish-time bounds -----------------------------------------------------------------------


async def test_an_approval_timeout_outside_its_bounds_is_refused_at_publish(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
) -> None:
    _ws_id, client = await _editor(workspace_factory, as_workspace)
    for bad in (0, 31 * 24 * 60 * 60 + 1):
        created = await client.post(
            "/api/v1/workflows",
            json={
                "name": "Bad approval",
                "draft": graph([node("gate", "approval", timeout_s=bad)]),
            },
        )
        assert created.status_code == 201, created.text
        published = await client.post(f"/api/v1/workflows/{created.json()['id']}/publish")
        assert published.status_code == 422, (bad, published.text)
        assert published.json()["code"] == "graph_invalid"
