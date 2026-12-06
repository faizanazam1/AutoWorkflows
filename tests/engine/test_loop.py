"""Loop Node (ticket 52, ADR-0009, spec "Durable waits, Loops and Sub-workflows").

A Loop Step runs its Body Workflow once per item as Child Runs, at most K at a time. Each child
that finishes lets the next one start (a `loop_refill` Job under the parent Run lock). When the
last child is done the Step resumes and aggregates the results in item order.

Driven through the HTTP API and the in-process engine. `_open_children` reads the Child Runs
directly, so the concurrency bound is checked after every unit of work, not only at the end.
"""

import uuid
from typing import Any

from httpx import AsyncClient
from sqlalchemy import text

from tests.faults.support import attempt_outcomes, get_run, steps_by_key
from tests.harness.auth import AsWorkspace, WorkspaceFactory
from tests.harness.database import TestDatabase
from tests.harness.engine import EngineHarness
from tests.harness.workflows import edge, graph, node

WORKFLOWS = "/api/v1/workflows"
RUNS = "/api/v1/runs"
ECHO = "test.echo"
LONG_DELAY_S = 3600
ITEMS_LIMIT = 100
# Enough steps for a 100-child loop with its refills, and small enough to catch a loop.
MANY_STEPS = 5000


def loop(key: str, body_id: str, items: str, **config: Any) -> dict[str, Any]:
    return node(key, "loop", workflow_id=body_id, items=items, **config)


def double_unless_two() -> dict[str, Any]:
    """A Body that fails for item 2 and doubles every other item (the Run's output)."""
    return graph(
        [node("check", "transform", expression="trigger.item = 2 ? $error('bad') : trigger.item")]
    )


def double_then_wait() -> dict[str, Any]:
    """A Body that fails for item 2, and otherwise waits on a long Delay, so it stays open."""
    return graph(
        [
            node(
                "check", "transform", expression="trigger.item = 2 ? $error('bad') : trigger.item"
            ),
            node("wait", "delay", duration_s=LONG_DELAY_S),
        ],
        [edge("e", "check", "wait")],
    )


async def _client(workspace_factory: WorkspaceFactory, as_workspace: AsWorkspace) -> AsyncClient:
    ws = await workspace_factory.create()
    return await as_workspace(ws.id, "editor")


async def _published(
    client: AsyncClient,
    draft: dict[str, Any],
    name: str,
    output_expression: str | None = None,
) -> str:
    created = await client.post(WORKFLOWS, json={"name": name, "draft": draft})
    assert created.status_code == 201, created.text
    workflow_id: str = created.json()["id"]
    if output_expression is not None:
        patched = await client.patch(
            f"{WORKFLOWS}/{workflow_id}", json={"output_expression": output_expression}
        )
        assert patched.status_code == 200, patched.text
    published = await client.post(f"{WORKFLOWS}/{workflow_id}/publish")
    assert published.status_code == 201, published.text
    return workflow_id


async def _start(
    client: AsyncClient, workflow_id: str, payload: dict[str, Any] | None = None
) -> str:
    response = await client.post(f"{WORKFLOWS}/{workflow_id}/runs", json={"payload": payload or {}})
    assert response.status_code == 201, response.text
    run_id: str = response.json()["id"]
    return run_id


async def _children(db: TestDatabase, run_id: str) -> list[dict[str, Any]]:
    """Every Child Run of the Run `run_id`, in item order."""
    async with db.owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT id, item_index, status, lineage_id, failure_reason, output "
                    "FROM runs WHERE parent_run_id = :run ORDER BY item_index"
                ),
                {"run": uuid.UUID(run_id)},
            )
        ).mappings()
        return [dict(row) for row in rows]


async def _open_children(db: TestDatabase, run_id: str) -> int:
    async with db.owner_engine.connect() as conn:
        count: int = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM runs WHERE parent_run_id = :run "
                    "AND status IN ('queued', 'running')"
                ),
                {"run": uuid.UUID(run_id)},
            )
        ).scalar_one()
    return count


async def _step(client: AsyncClient, run_id: str, key: str = "loop") -> dict[str, Any]:
    step: dict[str, Any] = (await steps_by_key(client, run_id))[key]
    return step


# ---- items validation: the Step fails fatally, never truncated ----------------------------------


async def test_items_that_are_not_an_array_fail_the_step_fatally(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("echo", ECHO)]), "Body")
    parent_id = await _published(client, graph([loop("loop", body_id, '{"a": 1}')]), "Parent")
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    step = await _step(client, run_id)
    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "loop_items_invalid"
    assert await attempt_outcomes(client, run_id, step["id"]) == ["failed"]
    assert (await get_run(client, run_id))["status"] == "failed"


async def test_more_than_one_hundred_items_fail_the_step_and_no_child_starts(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("echo", ECHO)]), "Body")
    parent_id = await _published(
        client, graph([loop("loop", body_id, f"[1..{ITEMS_LIMIT + 1}]")]), "Parent"
    )
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    step = await _step(client, run_id)
    assert step["error"]["error_class"] == "loop_items_too_many"
    assert await _children(db, run_id) == []


async def test_items_over_256_kib_of_compact_json_fail_the_step(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("echo", ECHO)]), "Body")
    parent_id = await _published(
        client, graph([loop("loop", body_id, "[trigger.blob, trigger.blob]")]), "Parent"
    )
    # Two strings of 130 KiB each: 260 KiB of JSON, over the 256 KiB limit.
    blob = "x" * (130 * 1024)
    run_id = await _start(client, parent_id, {"blob": blob})

    await engine_harness.run_until_idle()

    step = await _step(client, run_id)
    assert step["error"]["error_class"] == "loop_items_too_large"
    assert await _children(db, run_id) == []


async def test_exactly_one_hundred_items_are_allowed(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("echo", ECHO)]), "Body")
    parent_id = await _published(
        client, graph([loop("loop", body_id, f"[1..{ITEMS_LIMIT}]", concurrency=20)]), "Parent"
    )
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle(MANY_STEPS)

    assert (await get_run(client, run_id))["status"] == "succeeded"
    assert len(await _children(db, run_id)) == ITEMS_LIMIT
    assert len((await _step(client, run_id))["output"]) == ITEMS_LIMIT


async def test_an_empty_array_completes_at_once_with_no_children(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("echo", ECHO)]), "Body")
    parent_id = await _published(client, graph([loop("loop", body_id, "[]")]), "Parent")
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    step = await _step(client, run_id)
    assert step["status"] == "succeeded"
    assert step["output"] == []
    assert await _children(db, run_id) == []


# ---- concurrency bound --------------------------------------------------------------------------


async def test_at_most_k_children_are_open_at_once_and_each_finished_child_starts_the_next(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(
        client, graph([node("echo", ECHO)]), "Body", output_expression="trigger.item * 10"
    )
    parent_id = await _published(
        client, graph([loop("loop", body_id, "[1..12]", concurrency=3)]), "Parent"
    )
    run_id = await _start(client, parent_id)

    peak = 0
    for _ in range(MANY_STEPS):
        if not await engine_harness.worker.run_once():
            break
        open_now = await _open_children(db, run_id)
        assert open_now <= 3, f"{open_now} children open with a concurrency of 3"
        peak = max(peak, open_now)
    else:
        raise AssertionError("the loop did not finish")

    assert peak == 3
    assert (await get_run(client, run_id))["status"] == "succeeded"
    assert (await _step(client, run_id))["status"] == "succeeded"
    assert [child["status"] for child in await _children(db, run_id)] == ["succeeded"] * 12


# ---- collect and the failure policies -----------------------------------------------------------


async def test_collect_gives_the_results_in_item_order_with_mixed_success_and_failure(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(
        client, double_unless_two(), "Body", output_expression="steps.check.output * 10"
    )
    parent_id = await _published(
        client, graph([loop("loop", body_id, "[1, 2, 3, 4]", concurrency=2)]), "Parent"
    )
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    run = await get_run(client, run_id)
    assert run["status"] == "succeeded"
    step = await _step(client, run_id)
    assert step["status"] == "succeeded"
    output = step["output"]
    assert [entry["item_index"] for entry in output] == [0, 1, 2, 3]
    assert output[0] == {"item_index": 0, "ok": True, "output": 10}
    assert output[2] == {"item_index": 2, "ok": True, "output": 30}
    assert output[3] == {"item_index": 3, "ok": True, "output": 40}
    assert output[1]["ok"] is False
    assert "output" not in output[1]
    assert output[1]["error"]["error_class"] == "step_failed"


async def test_collect_false_gives_only_the_counts(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, double_unless_two(), "Body")
    parent_id = await _published(
        client,
        graph([loop("loop", body_id, "[1, 2, 3, 4]", collect=False)]),
        "Parent",
    )
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    assert (await _step(client, run_id))["output"] == {"total": 4, "succeeded": 3, "failed": 1}


async def test_continue_succeeds_the_step_and_the_run_when_some_children_fail(
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, double_unless_two(), "Body")
    parent_id = await _published(
        client, graph([loop("loop", body_id, "[1, 2, 3]", mode="continue")]), "Parent"
    )
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    assert (await get_run(client, run_id))["status"] == "succeeded"
    assert (await _step(client, run_id))["status"] == "succeeded"


async def test_fail_fast_fails_the_step_cancels_the_open_children_and_starts_no_more(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, double_then_wait(), "Body")
    parent_id = await _published(
        client,
        graph([loop("loop", body_id, "[1, 2, 3, 4, 5, 6]", concurrency=2, mode="fail_fast")]),
        "Parent",
    )
    run_id = await _start(client, parent_id)

    await engine_harness.run_until_idle()

    step = await _step(client, run_id)
    assert step["status"] == "failed"
    assert step["error"]["error_class"] == "loop_child_failed"
    assert (await get_run(client, run_id))["status"] == "failed"
    children = await _children(db, run_id)
    # Items 3 to 6 never started: only the two children first in flight exist.
    assert [child["item_index"] for child in children] == [0, 1]
    assert children[0]["status"] == "cancelled"
    assert children[1]["status"] == "failed"


# ---- cancellation of the parent -----------------------------------------------------------------


async def test_cancelling_the_parent_cancels_its_open_loop_children_and_starts_no_more(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(
        client, graph([node("wait", "delay", duration_s=LONG_DELAY_S)]), "Body"
    )
    parent_id = await _published(
        client, graph([loop("loop", body_id, "[1, 2, 3, 4, 5, 6, 7, 8]", concurrency=3)]), "Parent"
    )
    run_id = await _start(client, parent_id)
    await engine_harness.run_until_idle()
    assert await _open_children(db, run_id) == 3

    cancelled = await client.post(f"{RUNS}/{run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    await engine_harness.run_until_idle()

    children = await _children(db, run_id)
    assert [child["item_index"] for child in children] == [0, 1, 2]
    assert [child["status"] for child in children] == ["cancelled"] * 3
    assert (await get_run(client, run_id))["status"] == "cancelled"


# ---- Replay and Lineage -------------------------------------------------------------------------


async def test_a_replay_that_reruns_a_loop_gives_its_children_the_same_lineage_keys(
    db: TestDatabase,
    workspace_factory: WorkspaceFactory,
    as_workspace: AsWorkspace,
    engine_harness: EngineHarness,
) -> None:
    client = await _client(workspace_factory, as_workspace)
    body_id = await _published(client, graph([node("echo", ECHO)]), "Body")
    parent_id = await _published(
        client,
        graph(
            [
                loop("loop", body_id, "[1, 2]", concurrency=2),
                node("after", "test.scripted", outcome="fail"),
            ],
            [edge("e", "loop", "after")],
        ),
        "Parent",
    )
    failed_id = await _start(client, parent_id)
    await engine_harness.run_until_idle()
    original = await _children(db, failed_id)
    assert (await get_run(client, failed_id))["status"] == "failed"
    original_lineage = [child["lineage_id"] for child in original]
    # Each child has its own lineage key, so two children never share an Idempotency-Key.
    assert len(set(original_lineage)) == 2

    response = await client.post(f"{RUNS}/{failed_id}/replay", json={"from_node_key": "loop"})
    assert response.status_code == 201, response.text
    replay_id = response.json()["id"]
    await engine_harness.run_until_idle()

    replayed = await _children(db, replay_id)
    assert [child["lineage_id"] for child in replayed] == original_lineage
    assert {child["id"] for child in replayed}.isdisjoint({child["id"] for child in original})
    assert [child["item_index"] for child in replayed] == [0, 1]
