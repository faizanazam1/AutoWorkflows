"""Starter workflows: the working examples a user can start from (spec "Starter workflows").

Each starter runs with no credentials, no email and no outbound network: it uses only Transform,
Condition, Delay and Sub-workflow Nodes. A starter is plain Graph JSON. `api.routes.starters`
creates a new Workflow from one, through the same checks Publish uses where it publishes.

Starters read their Test Run payload as optional. The Test Run panel starts with `{}`, so each one
must still succeed without a payload, and it shows something sensible when it gets one.

A starter may refer to an earlier one by its `key` (the Sub-workflow in "Parent and child" calls
"Hello, world"). It lists those keys in `requires`: creating the starter also creates and
publishes the Workflows it calls, because a Sub-workflow can call only a published Workflow.
"""

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

Graph = dict[str, Any]
# Given the ids of the samples seeded before this one (by key), builds its Draft.
Build = Callable[[Mapping[str, uuid.UUID]], Graph]


@dataclass(frozen=True)
class SampleWorkflow:
    key: str
    name: str
    description: str
    build: Build
    # The Workflow's output Expression. It is the Run's output, and a Sub-workflow's output for
    # its parent, so each sample names its last Step.
    output_expression: str
    # Keys of the starters this one calls. They are created and published with it.
    requires: tuple[str, ...] = ()


def _node(key: str, node_type: str, name: str, **config: Any) -> dict[str, Any]:
    return {
        "key": key,
        "type": node_type,
        "type_version": 1,
        "name": name,
        "config": config,
    }


def _edge(edge_id: str, source: str, to: str, port: str = "main") -> dict[str, Any]:
    return {"id": edge_id, "from": source, "port": port, "to": to}


def _graph(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> Graph:
    return {"schema_version": 1, "nodes": nodes, "edges": edges}


def _hello(_: Mapping[str, uuid.UUID]) -> Graph:
    # Reads `trigger.name` for a direct Run, or `trigger.input.name` when a parent calls it.
    greeting = (
        '"Hello, " & (trigger.name ? trigger.name'
        ' : (trigger.input.name ? trigger.input.name : "world")) & "!"'
    )
    return _graph(
        [_node("greet", "transform", "Greet", expression=f'{{"greeting": {greeting}}}')],
        [],
    )


def _router(_: Mapping[str, uuid.UUID]) -> Graph:
    # A missing `total` makes the comparison false, so an empty payload takes the standard branch.
    return _graph(
        [
            _node("check", "condition", "Is it large?", expression="trigger.total >= 100"),
            _node(
                "large",
                "transform",
                "Priority route",
                expression='{"route": "priority", "total": trigger.total}',
            ),
            _node(
                "small",
                "transform",
                "Standard route",
                expression='{"route": "standard", "total": trigger.total}',
            ),
            # The branch not taken is Skipped, and its Step output reads as null.
            _node(
                "merge",
                "transform",
                "Merge",
                expression="steps.large.output ? steps.large.output : steps.small.output",
            ),
        ],
        [
            _edge("e_check_large", "check", "large", port="true"),
            _edge("e_check_small", "check", "small", port="false"),
            _edge("e_large_merge", "large", "merge"),
            _edge("e_small_merge", "small", "merge"),
        ],
    )


def _steady(_: Mapping[str, uuid.UUID]) -> Graph:
    return _graph(
        [
            _node("pause", "delay", "Pause", duration_s=3),
            _node(
                "report",
                "transform",
                "Report",
                expression='{"finished": true, "waited_s": steps.pause.output.waited_s}',
            ),
        ],
        [_edge("e_pause_report", "pause", "report")],
    )


def _parent(ids: Mapping[str, uuid.UUID]) -> Graph:
    return _graph(
        [
            _node(
                "call",
                "subworkflow",
                "Call Hello, world",
                workflow_id=str(ids["hello"]),
                input={"name": "from the parent"},
            ),
        ],
        [],
    )


SAMPLES: tuple[SampleWorkflow, ...] = (
    SampleWorkflow(
        "hello",
        "Hello, world",
        "Greets whoever is in the payload, or the world. The smallest working Workflow.",
        _hello,
        "steps.greet.output",
    ),
    SampleWorkflow(
        "router",
        "Order router",
        "Sends large orders down a priority route and the rest down a standard one.",
        _router,
        "steps.merge.output",
    ),
    SampleWorkflow(
        "steady",
        "Slow and steady",
        "Waits a few seconds, then reports how long it waited.",
        _steady,
        "steps.report.output",
    ),
    SampleWorkflow(
        "parent",
        "Parent and child",
        "Calls the Hello, world Workflow as a Sub-workflow and returns its answer.",
        _parent,
        "steps.call.output",
        requires=("hello",),
    ),
)
STARTERS_BY_KEY = {sample.key: sample for sample in SAMPLES}
