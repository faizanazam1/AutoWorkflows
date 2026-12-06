"""Edge states and trigger rules (ADR-0003, spec "Graph model, Edge states and trigger rules").

When a Step finishes, every outgoing Edge gets a state: fired, skipped or upstream_failed. A
target Step's trigger rule is evaluated over its incoming Edge states once all of them are known.
Pure functions only: no I/O, no clock.
"""

from collections.abc import Mapping, Sequence
from typing import Literal

from autoworkflows.domain.graph import ERROR_PORT

EdgeState = Literal["fired", "skipped", "upstream_failed"]
TargetStatus = Literal["queued", "skipped", "upstream_failed"]
SourceOutcome = Literal["succeeded", "failed", "skipped", "upstream_failed"]

_EDGE_STATES: frozenset[str] = frozenset(("fired", "skipped", "upstream_failed"))
_RULES: frozenset[str] = frozenset(
    ("none_failed_min_one_success", "all_success", "all_done", "one_success")
)


def evaluate_trigger_rule(rule: str, edge_states: Mapping[str, str]) -> TargetStatus:
    """The status a Step gets once all its incoming Edges have a state.

    none_failed_min_one_success (default): any upstream_failed -> upstream_failed; else at least
        one fired -> queued; else skipped.
    all_success: all fired -> queued; any upstream_failed -> upstream_failed; else skipped.
    all_done: always queued.
    one_success: at least one fired -> queued; else any upstream_failed -> upstream_failed; else
        skipped.
    """
    if rule not in _RULES:
        raise ValueError(f"unknown trigger rule {rule!r}")
    states = list(edge_states.values())
    for state in states:
        if state not in _EDGE_STATES:
            raise ValueError(f"unknown edge state {state!r}")

    fired = sum(1 for state in states if state == "fired")
    any_upstream_failed = any(state == "upstream_failed" for state in states)

    if rule == "none_failed_min_one_success":
        if any_upstream_failed:
            return "upstream_failed"
        return "queued" if fired >= 1 else "skipped"
    if rule == "all_success":
        if fired == len(states):
            return "queued"
        if any_upstream_failed:
            return "upstream_failed"
        return "skipped"
    if rule == "all_done":
        return "queued"
    # one_success
    if fired >= 1:
        return "queued"
    if any_upstream_failed:
        return "upstream_failed"
    return "skipped"


def outgoing_edge_states(
    outcome: SourceOutcome,
    edges: Sequence[tuple[str, str]],
    *,
    emitted_port: str | None = None,
    handled: bool = False,
) -> dict[str, EdgeState]:
    """The state of each outgoing Edge of a Step that has just finished.

    `edges` is a sequence of (edge_id, port) for the Step's outgoing Edges.

    succeeded: the Edges on `emitted_port` fire, the others are skipped.
    failed: an unhandled failure makes every outgoing Edge upstream_failed. A handled failure
        (routed through the error port) behaves like a success that emitted `error`.
    skipped: every outgoing Edge is skipped.
    upstream_failed: every outgoing Edge is upstream_failed.
    """
    if outcome == "skipped":
        return {edge_id: "skipped" for edge_id, _ in edges}
    if outcome == "upstream_failed":
        return {edge_id: "upstream_failed" for edge_id, _ in edges}
    if outcome == "failed" and not handled:
        return {edge_id: "upstream_failed" for edge_id, _ in edges}

    port = ERROR_PORT if outcome == "failed" else emitted_port
    if outcome == "succeeded" and port is None:
        raise ValueError("a succeeded Step must name the port it emitted")
    return {edge_id: ("fired" if edge_port == port else "skipped") for edge_id, edge_port in edges}


__all__ = [
    "EdgeState",
    "SourceOutcome",
    "TargetStatus",
    "evaluate_trigger_rule",
    "outgoing_edge_states",
]
