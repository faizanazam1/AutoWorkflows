"""Pure tests for trigger rules and Edge states. No database, no app, no fixtures."""

import itertools

import pytest

from autoworkflows.domain.trigger_rules import evaluate_trigger_rule, outgoing_edge_states

RULES = ("none_failed_min_one_success", "all_success", "all_done", "one_success")
STATES = ("fired", "skipped", "upstream_failed")


def _states(*values: str) -> dict[str, str]:
    return {f"e{i}": value for i, value in enumerate(values)}


# Expected status per rule for every multiset of 1 to 3 incoming states. Each list follows the
# order of itertools.combinations_with_replacement(STATES, n) for n = 1, 2, 3, which is:
#   size 1: f s u
#   size 2: ff fs fu ss su uu
#   size 3: fff ffs ffu fss fsu fuu sss ssu suu uuu
# (f = fired, s = skipped, u = upstream_failed). Written out by hand from the rule definitions.
EXPECTED_BY_RULE: dict[str, list[str]] = {
    "none_failed_min_one_success": [
        "queued",
        "skipped",
        "upstream_failed",
        "queued",
        "queued",
        "upstream_failed",
        "skipped",
        "upstream_failed",
        "upstream_failed",
        "queued",
        "queued",
        "upstream_failed",
        "queued",
        "upstream_failed",
        "upstream_failed",
        "skipped",
        "upstream_failed",
        "upstream_failed",
        "upstream_failed",
    ],
    "all_success": [
        "queued",
        "skipped",
        "upstream_failed",
        "queued",
        "skipped",
        "upstream_failed",
        "skipped",
        "upstream_failed",
        "upstream_failed",
        "queued",
        "skipped",
        "upstream_failed",
        "skipped",
        "upstream_failed",
        "upstream_failed",
        "skipped",
        "upstream_failed",
        "upstream_failed",
        "upstream_failed",
    ],
    "all_done": ["queued"] * 19,
    "one_success": [
        "queued",
        "skipped",
        "upstream_failed",
        "queued",
        "queued",
        "queued",
        "skipped",
        "upstream_failed",
        "upstream_failed",
        "queued",
        "queued",
        "queued",
        "queued",
        "queued",
        "queued",
        "skipped",
        "upstream_failed",
        "upstream_failed",
        "upstream_failed",
    ],
}


def _multisets() -> list[tuple[str, ...]]:
    return [
        combo
        for size in (1, 2, 3)
        for combo in itertools.combinations_with_replacement(STATES, size)
    ]


def test_every_rule_over_every_state_mix_matches_the_table() -> None:
    """All 4 rules x all 19 multisets of 1 to 3 incoming states: 76 cases."""
    multisets = _multisets()
    assert len(multisets) == 3 + 6 + 10
    checked = 0
    for rule in RULES:
        expected = EXPECTED_BY_RULE[rule]
        assert len(expected) == len(multisets)
        for combo, want in zip(multisets, expected, strict=True):
            assert evaluate_trigger_rule(rule, _states(*combo)) == want, (rule, combo)
            checked += 1
    assert checked == 4 * 19


@pytest.mark.parametrize("rule", RULES)
def test_order_of_incoming_edges_does_not_matter(rule: str) -> None:
    a = {"x": "fired", "y": "skipped", "z": "upstream_failed"}
    b = {"z": "upstream_failed", "x": "fired", "y": "skipped"}
    assert evaluate_trigger_rule(rule, a) == evaluate_trigger_rule(rule, b)


def test_default_rule_lets_a_merge_run_after_a_branch_skips() -> None:
    """The reason the default is not all_success: a merge after a Condition branch still runs."""
    assert evaluate_trigger_rule("none_failed_min_one_success", _states("fired", "skipped")) == (
        "queued"
    )
    assert evaluate_trigger_rule("all_success", _states("fired", "skipped")) == "skipped"


def test_unknown_rule_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown trigger rule"):
        evaluate_trigger_rule("any", _states("fired"))


def test_unknown_edge_state_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown edge state"):
        evaluate_trigger_rule("all_done", {"e0": "queued"})


# ---- outgoing_edge_states -------------------------------------------------------------------

EDGES = (("e_main", "main"), ("e_alt", "alt"), ("e_error", "error"))


def test_succeeded_fires_the_emitted_port_and_skips_the_rest() -> None:
    assert outgoing_edge_states("succeeded", EDGES, emitted_port="main") == {
        "e_main": "fired",
        "e_alt": "skipped",
        "e_error": "skipped",
    }


def test_succeeded_on_alt_routes_to_the_alt_edge() -> None:
    assert outgoing_edge_states("succeeded", EDGES, emitted_port="alt") == {
        "e_main": "skipped",
        "e_alt": "fired",
        "e_error": "skipped",
    }


def test_unhandled_failure_makes_every_outgoing_edge_upstream_failed_including_error_edges() -> (
    None
):
    assert outgoing_edge_states("failed", EDGES) == {
        "e_main": "upstream_failed",
        "e_alt": "upstream_failed",
        "e_error": "upstream_failed",
    }


def test_handled_failure_fires_the_error_edge_and_skips_the_rest() -> None:
    assert outgoing_edge_states("failed", EDGES, handled=True) == {
        "e_main": "skipped",
        "e_alt": "skipped",
        "e_error": "fired",
    }


def test_skipped_source_skips_every_outgoing_edge() -> None:
    assert set(outgoing_edge_states("skipped", EDGES).values()) == {"skipped"}


def test_upstream_failed_source_marks_every_outgoing_edge_upstream_failed() -> None:
    assert set(outgoing_edge_states("upstream_failed", EDGES).values()) == {"upstream_failed"}


def test_succeeded_without_a_port_is_rejected() -> None:
    with pytest.raises(ValueError, match="must name the port"):
        outgoing_edge_states("succeeded", EDGES)


def test_a_step_with_no_outgoing_edges_gets_an_empty_map() -> None:
    assert outgoing_edge_states("failed", ()) == {}
    assert outgoing_edge_states("succeeded", (), emitted_port="main") == {}
