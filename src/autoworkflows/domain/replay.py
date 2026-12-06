"""Replay planning (spec "Cancellation, Replay and Re-run"; ticket 28).

A Replay starts from some Nodes, the replay points. Every Step reachable from a replay point
(the point itself included) runs again. Every other Step is copied from the original Run: its
status, output, emitted port, handled flag and Edge states are kept, so the Steps downstream of
it resolve exactly as they did before. A copied Step that did not finish cleanly (cancelled, or
an unhandled failure, or upstream of one) cannot be copied, so it becomes a replay point too.

Pure: no I/O and no clock. The plan is written by the runs layer (runs/replay.py).
"""

from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Literal

from autoworkflows.domain.graph import EdgeSpec, Graph
from autoworkflows.domain.trigger_rules import evaluate_trigger_rule, outgoing_edge_states

PlanKind = Literal["reused", "queued", "pending", "skipped", "upstream_failed"]


class ReplayPlanError(ValueError):
    """The plan cannot be made from these inputs: an unknown replay point, or a Step with no
    recorded state for an Edge. A caller that validated its input never sees this."""


@dataclass(frozen=True)
class OriginalStep:
    """What the plan needs to know about a Step of the original Run."""

    status: str
    handled: bool | None
    edge_states: Mapping[str, str]


@dataclass(frozen=True)
class NodePlan:
    kind: PlanKind
    # Incoming Edge states known so far, by Edge id.
    edge_states: dict[str, str] = field(default_factory=dict[str, str])
    # Incoming Edges still without a state. Zero for every kind but `pending`.
    pending_deps: int = 0


@dataclass(frozen=True)
class ReplayPlan:
    """`points` is the replay point set after closure, in graph order. `nodes` maps every Node
    key to its plan. Steps of kind queued and pending are not terminal and count as pending."""

    points: tuple[str, ...]
    nodes: dict[str, NodePlan]

    @property
    def pending_steps(self) -> int:
        return sum(1 for node in self.nodes.values() if node.kind in ("queued", "pending"))


def is_reusable(step: OriginalStep) -> bool:
    """A Step whose result a Replay can copy: it finished, and its Edges say how it went."""
    if step.status in ("succeeded", "skipped"):
        return True
    return step.status == "failed" and step.handled is True


def default_replay_points(graph: Graph, originals: Mapping[str, OriginalStep]) -> list[str]:
    """The Steps a Replay starts from when none is named: every unhandled failure, every
    upstream_failed Step and every cancelled Step, in graph order. Each is downstream of, or is,
    an unhandled failure or a cancellation."""
    return [
        node.key
        for node in graph.nodes
        if originals[node.key].status in ("upstream_failed", "cancelled")
        or (originals[node.key].status == "failed" and not originals[node.key].handled)
    ]


def plan_replay(
    graph: Graph, originals: Mapping[str, OriginalStep], points: Iterable[str]
) -> ReplayPlan:
    nodes = [node.key for node in graph.nodes]
    outgoing: dict[str, list[EdgeSpec]] = {key: [] for key in nodes}
    incoming: dict[str, list[EdgeSpec]] = {key: [] for key in nodes}
    for edge in graph.edges:
        outgoing[edge.from_].append(edge)
        incoming[edge.to].append(edge)
    for key in nodes:
        if key not in originals:
            raise ReplayPlanError(f"the original run has no step for node {key!r}")

    chosen = set(points)
    unknown = chosen.difference(nodes)
    if unknown:
        raise ReplayPlanError(f"unknown replay point {sorted(unknown)[0]!r}")
    # Every Step that cannot be copied is re-run as well, which may pull in more Steps downstream.
    while True:
        downstream = _reachable(chosen, outgoing)
        bad = {key for key in nodes if key not in downstream and not is_reusable(originals[key])}
        if not bad:
            break
        chosen |= bad

    # Incoming Edges from copied Steps are already resolved: their states are the original ones.
    states: dict[str, dict[str, str]] = {}
    pending: dict[str, int] = {}
    for key in nodes:
        if key not in downstream:
            continue
        known: dict[str, str] = {}
        for edge in incoming[key]:
            if edge.from_ in downstream:
                continue
            state = originals[key].edge_states.get(edge.id)
            if state is None:
                raise ReplayPlanError(f"the original run recorded no state for edge {edge.id!r}")
            known[edge.id] = state
        states[key] = known
        pending[key] = len(incoming[key]) - len(known)

    # Resolve Steps whose Edges are all known, in the order the engine would: a Step whose trigger
    # rule says skipped or upstream_failed is terminal and resolves its own targets in turn.
    kinds: dict[str, PlanKind] = {}
    ready = deque(key for key in nodes if key in downstream and pending[key] == 0)
    rules = {node.key: node.trigger_rule for node in graph.nodes}
    while ready:
        key = ready.popleft()
        # A root Step has no Edges to wait for: it is queued, as a new Run queues its roots.
        status = "queued" if not incoming[key] else evaluate_trigger_rule(rules[key], states[key])
        if status == "queued":
            kinds[key] = "queued"
            continue
        kinds[key] = status
        edges = outgoing[key]
        if not edges:
            continue
        resolved = outgoing_edge_states(status, [(edge.id, edge.port) for edge in edges])
        for edge in edges:
            states[edge.to][edge.id] = resolved[edge.id]
            pending[edge.to] -= 1
            if pending[edge.to] == 0:
                ready.append(edge.to)

    plan: dict[str, NodePlan] = {}
    for key in nodes:
        if key not in downstream:
            plan[key] = NodePlan("reused", dict(originals[key].edge_states))
        elif key in kinds:
            plan[key] = NodePlan(kinds[key], dict(states[key]))
        else:
            plan[key] = NodePlan("pending", dict(states[key]), pending[key])
    return ReplayPlan(points=tuple(key for key in nodes if key in chosen), nodes=plan)


def _reachable(start: Iterable[str], outgoing: Mapping[str, list[EdgeSpec]]) -> set[str]:
    seen = set(start)
    frontier = list(seen)
    while frontier:
        key = frontier.pop()
        for edge in outgoing[key]:
            if edge.to not in seen:
                seen.add(edge.to)
                frontier.append(edge.to)
    return seen


__all__ = [
    "NodePlan",
    "OriginalStep",
    "PlanKind",
    "ReplayPlan",
    "ReplayPlanError",
    "default_replay_points",
    "is_reusable",
    "plan_replay",
]
