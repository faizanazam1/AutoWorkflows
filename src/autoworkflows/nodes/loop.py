"""Loop Node: run a Body Workflow once per item, at most K at a time, and collect the results
(ticket 52, ADR-0009, spec "Durable waits, Loops and Sub-workflows").

The first execution checks the items and spawns the first K children. The items, the Step's input
and the settings are stored in the Step's state, so every later child is built from it. The engine
starts the rest: each child that finishes queues a `loop_refill` Job (runs/children.py), which keeps
the window at K (engine/loop_refill.py).

When every child is done the Step resumes with `children_done` and aggregates. `collect: true`
gives `[{item_index, ok, output | error}]` in item order; `collect: false` gives
`{total, succeeded, failed}`. `fail_fast` fails the Step on the first failed child (the engine has
already cancelled the open ones), and `continue` succeeds with the failures reported.
"""

import json
import uuid
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, Field

from autoworkflows.nodes.sdk import (
    Complete,
    Fail,
    NodeResult,
    NodeType,
    RetryPolicy,
    StepContext,
    Suspend,
    body_workflow_field,
    expression_field,
)

# The limits of the items Expression. Over either one the Step fails; the list is never truncated.
# The item count is the `loop_items` quota (settings); the size is fixed.
MAX_ITEMS_BYTES = 256 * 1024


class LoopConfig(BaseModel):
    # The items to process, a JSONata Expression that must return an array.
    items: str = expression_field(min_length=1)
    # The Body Workflow in this Workspace. Publish pins its active version.
    workflow_id: uuid.UUID = body_workflow_field()
    # What each child receives as its `trigger.input`. Optional, evaluated once.
    input: str | None = expression_field(default=None, min_length=1)
    concurrency: int = Field(default=5, ge=1, le=20)
    collect: bool = True
    mode: Literal["continue", "fail_fast"] = "continue"


class LoopNode(NodeType):
    type: ClassVar[str] = "loop"
    version: ClassVar[int] = 1
    Config = LoopConfig
    ports: ClassVar[tuple[str, ...]] = ("main",)
    expression_fields: ClassVar[tuple[str, ...]] = ("/items", "/input")
    # The Body Workflow id is a literal, never a Template (ADR-0009).
    literal_fields: ClassVar[tuple[str, ...]] = ("/workflow_id",)
    body_workflow_fields: ClassVar[tuple[str, ...]] = ("/workflow_id",)
    # The Loop's own Step is not retried: its children already retried their own Steps.
    default_retry: ClassVar[RetryPolicy] = RetryPolicy(max_attempts=1)

    async def execute(self, ctx: StepContext, config: BaseModel) -> NodeResult:
        assert isinstance(config, LoopConfig)
        if ctx.resume is None:
            return await _start(ctx, config)
        return _finish(ctx.state, ctx.resume)


async def _start(ctx: StepContext, config: LoopConfig) -> NodeResult:
    items = await ctx.evaluate(config.items)
    refusal = _items_refusal(items, ctx.quotas.loop_items)
    if refusal is not None:
        return refusal
    assert isinstance(items, list)
    input_value = None if config.input is None else await ctx.evaluate(config.input)
    if not items:
        return Complete(output=_aggregate(config.collect, [], total=0))
    state = {
        "items": items,
        "input": input_value,
        "concurrency": config.concurrency,
        "mode": config.mode,
        "collect": config.collect,
    }
    first = [
        {"item": item, "index": index, "input": input_value}
        for index, item in enumerate(items[: config.concurrency])
    ]
    return Suspend(spawn_children=first, state=state)


def _items_refusal(items: Any, max_items: int) -> Fail | None:
    """Why the items cannot be looped over, or None when they can."""
    if not isinstance(items, list):
        kind = "nothing" if items is None else type(items).__name__
        return Fail(
            "loop_items_invalid",
            f"the items Expression must return an array, not {kind}",
            retryable=False,
        )
    if len(items) > max_items:
        return Fail(
            "loop_items_too_many",
            f"the items Expression returned {len(items)} items; the limit is {max_items}",
            retryable=False,
        )
    size = len(json.dumps(items, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
    if size > MAX_ITEMS_BYTES:
        return Fail(
            "loop_items_too_large",
            f"the items are {size} bytes of JSON; the limit is {MAX_ITEMS_BYTES}",
            retryable=False,
        )
    return None


def _finish(state: Any, resume: dict[str, Any]) -> NodeResult:
    """The Step resumed. The engine queues it with the results of every child, or with a refusal
    when it could not start the next child."""
    payload = resume.get("payload") or {}
    if resume.get("reason") != "children_done" or not isinstance(state, dict):
        return Fail("loop_incomplete", "the Loop resumed without its children's results")
    if payload.get("refused"):
        return Fail("child_refused", f"a Child Run could not be started: {payload['refused']}")
    results: list[dict[str, Any]] = sorted(payload.get("results") or [], key=_index_of)
    if state.get("mode") == "fail_fast":
        for result in results:
            if not result.get("ok"):
                error = result.get("error") or {}
                return Fail(
                    "loop_child_failed",
                    f"child {result.get('index')} ended as {error.get('error_class', 'failed')}",
                )
    total = len(state.get("items") or [])
    if len(results) != total:
        return Fail("loop_incomplete", f"{len(results)} of {total} children had finished")
    return Complete(output=_aggregate(bool(state.get("collect", True)), results, total=total))


def _index_of(result: dict[str, Any]) -> int:
    index: int = result.get("index", 0)
    return index


def _aggregate(collect: bool, results: list[dict[str, Any]], *, total: int) -> Any:
    if collect:
        return [_entry(result) for result in results]
    succeeded = sum(1 for result in results if result.get("ok"))
    return {"total": total, "succeeded": succeeded, "failed": total - succeeded}


def _entry(result: dict[str, Any]) -> dict[str, Any]:
    if result.get("ok"):
        return {"item_index": result.get("index"), "ok": True, "output": result.get("output")}
    return {"item_index": result.get("index"), "ok": False, "error": result.get("error")}
