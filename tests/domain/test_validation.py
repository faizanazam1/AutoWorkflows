"""Pure tests for graph validation. No database, no app, no fixtures."""

import json
import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel

from autoworkflows.domain.graph import Graph
from autoworkflows.domain.templates import ExpressionSyntaxError
from autoworkflows.domain.validation import GraphError, NodeTypeInfo, validate_graph


class _EchoConfig(BaseModel):
    n: int


@dataclass(frozen=True)
class _EchoInfo:
    ports: tuple[str, ...] = ("main", "alt")
    expression_fields: tuple[str, ...] = ()
    local_expression_roots: dict[str, str] = field(default_factory=dict)
    body_workflow_fields: tuple[str, ...] = ()

    def validate_config(self, config: dict[str, Any]) -> list[tuple[str, str, str]]:
        try:
            _EchoConfig.model_validate(config)
        except Exception as exc:  # the fake catalog only needs one error shape
            return [("/n", "invalid", str(exc).splitlines()[0])]
        return []


@dataclass(frozen=True)
class _ExprInfo(_EchoInfo):
    """Like echo, but its /expr field holds a raw expression."""

    expression_fields: tuple[str, ...] = ("/expr",)


class _Catalog:
    """Knows echo version 1 (ports main and alt, config {n: int}) and exprecho version 1,
    which has the same config plus a raw expression field /expr."""

    def lookup(self, type: str, version: int) -> NodeTypeInfo | None:
        if (type, version) == ("echo", 1):
            return _EchoInfo()
        if (type, version) == ("exprecho", 1):
            return _ExprInfo()
        return None


CATALOG = _Catalog()


def _size(raw: object) -> int:
    return len(json.dumps(raw, separators=(",", ":")).encode("utf-8"))


def _validate(raw: object) -> tuple[Graph | None, list[GraphError]]:
    return validate_graph(raw, CATALOG, raw_size_bytes=_size(raw))


def _node(key: str, type: str = "echo", version: int = 1, **extra: Any) -> dict[str, Any]:
    return {"key": key, "type": type, "type_version": version, "config": {"n": 1}, **extra}


def _edge(edge_id: str, src: str, port: str, dst: str) -> dict[str, Any]:
    return {"id": edge_id, "from": src, "port": port, "to": dst}


def _graph(
    nodes: list[dict[str, Any]], edges: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {"schema_version": 1, "nodes": nodes, "edges": edges or []}


def _codes(errors: list[GraphError]) -> list[str]:
    return [e.code for e in errors]


def _only(errors: list[GraphError], code: str) -> list[GraphError]:
    return [e for e in errors if e.code == code]


# ---- valid graphs and the model ---------------------------------------------------------


def test_valid_graph_returns_graph_and_no_errors() -> None:
    raw = _graph(
        [_node("a"), _node("b")],
        [_edge("e1", "a", "main", "b"), _edge("e2", "a", "error", "b")],
    )
    graph, errors = _validate(raw)
    assert errors == []
    assert graph is not None
    assert [e.from_ for e in graph.edges] == ["a", "a"]


def test_edge_from_alias_is_parsed_and_serialized_with_from() -> None:
    graph, errors = _validate(_graph([_node("a"), _node("b")], [_edge("e1", "a", "main", "b")]))
    assert errors == []
    assert graph is not None
    assert graph.model_dump(by_alias=True)["edges"][0]["from"] == "a"


def test_single_node_graph_with_no_edges_is_valid() -> None:
    _, errors = _validate(_graph([_node("only")]))
    assert errors == []


def test_error_to_dict_omits_missing_keys() -> None:
    err = GraphError(path="/nodes/0", code="cycle", message="m", node_key="a")
    assert err.to_dict() == {"path": "/nodes/0", "code": "cycle", "message": "m", "node_key": "a"}
    assert "edge_id" not in err.to_dict()


# ---- shape -----------------------------------------------------------------------------


def test_missing_node_key_is_invalid_shape_with_pointer() -> None:
    raw = _graph([{"type": "echo", "type_version": 1}])
    graph, errors = _validate(raw)
    assert graph is None
    assert _codes(errors) == ["invalid_shape"]
    assert errors[0].path == "/nodes/0/key"
    assert errors[0].node_key is None


def test_typo_in_edge_field_is_invalid_shape_naming_the_edge() -> None:
    edge = {"id": "e1", "form": "a", "port": "main", "to": "b"}
    graph, errors = _validate(_graph([_node("a"), _node("b")], [edge]))
    assert graph is None
    shape = _only(errors, "invalid_shape")
    assert shape, errors
    assert shape[0].edge_id == "e1"
    assert shape[0].path == "/edges/0/from"


def test_shape_error_on_node_reports_node_key_when_known() -> None:
    raw = _graph([_node("a", timeout_s=9999)])
    graph, errors = _validate(raw)
    assert graph is None
    assert len(errors) == 1
    assert errors[0].code == "invalid_shape"
    assert errors[0].path == "/nodes/0/timeout_s"
    assert errors[0].node_key == "a"


def test_shape_errors_are_one_per_pydantic_error() -> None:
    raw = _graph([{"type": "echo"}, {"key": "b"}])
    _, errors = _validate(raw)
    assert _codes(errors) == ["invalid_shape"] * 4


# ---- rule 9: size ----------------------------------------------------------------------


def test_oversized_graph_is_graph_too_large_and_other_rules_still_run() -> None:
    raw = _graph([_node("Bad-Key")])
    graph, errors = validate_graph(raw, CATALOG, raw_size_bytes=512 * 1024 + 1)
    assert graph is None
    assert _codes(errors) == ["graph_too_large", "invalid_key"]
    assert errors[0].path == ""


def test_graph_exactly_at_size_limit_is_not_too_large() -> None:
    _, errors = validate_graph(_graph([_node("a")]), CATALOG, raw_size_bytes=512 * 1024)
    assert errors == []


# ---- rule 1: node count ----------------------------------------------------------------


def test_zero_nodes_is_node_count() -> None:
    _, errors = _validate(_graph([]))
    assert _codes(errors) == ["node_count"]


def test_one_hundred_and_one_nodes_is_node_count() -> None:
    nodes = [_node(f"n{i}") for i in range(101)]
    _, errors = _validate(_graph(nodes))
    assert _codes(errors) == ["node_count"]


def test_one_hundred_nodes_is_allowed() -> None:
    nodes = [_node(f"n{i}") for i in range(100)]
    _, errors = _validate(_graph(nodes))
    assert errors == []


# ---- rule 2: keys ----------------------------------------------------------------------


def test_key_pattern_violation_is_invalid_key() -> None:
    _, errors = _validate(_graph([_node("Bad-Key")]))
    assert _codes(errors) == ["invalid_key"]
    assert errors[0].path == "/nodes/0/key"
    assert errors[0].node_key == "Bad-Key"


def test_key_longer_than_40_characters_is_invalid_key() -> None:
    _, errors = _validate(_graph([_node("a" * 41)]))
    assert _codes(errors) == ["invalid_key"]


def test_duplicate_keys_report_one_error_per_extra_occurrence() -> None:
    _, errors = _validate(_graph([_node("a"), _node("a"), _node("a")]))
    dups = _only(errors, "duplicate_key")
    assert [e.path for e in dups] == ["/nodes/1/key", "/nodes/2/key"]
    assert all(e.node_key == "a" for e in dups)


# ---- rule 3: types and config ----------------------------------------------------------


def test_unknown_type_is_unknown_node_type() -> None:
    _, errors = _validate(_graph([_node("a", type="nope")]))
    assert _codes(errors) == ["unknown_node_type"]
    assert errors[0].path == "/nodes/0/type"
    assert errors[0].node_key == "a"


def test_unknown_type_version_is_unknown_node_type() -> None:
    _, errors = _validate(_graph([_node("a", version=2)]))
    assert _codes(errors) == ["unknown_node_type"]


def test_invalid_config_points_inside_config() -> None:
    _, errors = _validate(_graph([{**_node("a"), "config": {"n": "not an int"}}]))
    assert _codes(errors) == ["invalid_config"]
    assert errors[0].path == "/nodes/0/config/n"
    assert errors[0].node_key == "a"


# ---- rule 4: edge endpoints and ports --------------------------------------------------


def test_edge_to_missing_node_is_unknown_node() -> None:
    raw = _graph([_node("a")], [_edge("e1", "a", "main", "ghost")])
    _, errors = _validate(raw)
    assert _codes(errors) == ["unknown_node"]
    assert errors[0].path == "/edges/0/to"
    assert errors[0].edge_id == "e1"


def test_edge_from_missing_node_is_unknown_node() -> None:
    raw = _graph([_node("a")], [_edge("e1", "ghost", "main", "a")])
    _, errors = _validate(raw)
    assert _codes(errors) == ["unknown_node"]
    assert errors[0].path == "/edges/0/from"


def test_port_not_declared_by_source_is_invalid_port() -> None:
    raw = _graph([_node("a"), _node("b")], [_edge("e1", "a", "nope", "b")])
    _, errors = _validate(raw)
    assert _codes(errors) == ["invalid_port"]
    assert errors[0].path == "/edges/0/port"
    assert errors[0].edge_id == "e1"


def test_error_port_is_always_valid() -> None:
    raw = _graph([_node("a"), _node("b")], [_edge("e1", "a", "error", "b")])
    _, errors = _validate(raw)
    assert errors == []


def test_port_check_skipped_when_source_type_is_unknown() -> None:
    raw = _graph([_node("a", type="nope"), _node("b")], [_edge("e1", "a", "whatever", "b")])
    _, errors = _validate(raw)
    assert _codes(errors) == ["unknown_node_type"]


# ---- rule 5: duplicates and self-loops -------------------------------------------------


def test_duplicate_edge_same_from_port_to() -> None:
    raw = _graph(
        [_node("a"), _node("b")],
        [_edge("e1", "a", "main", "b"), _edge("e2", "a", "main", "b")],
    )
    _, errors = _validate(raw)
    assert _codes(errors) == ["duplicate_edge"]
    assert errors[0].edge_id == "e2"


def test_same_nodes_on_different_ports_is_not_a_duplicate() -> None:
    raw = _graph(
        [_node("a"), _node("b")],
        [_edge("e1", "a", "main", "b"), _edge("e2", "a", "alt", "b")],
    )
    _, errors = _validate(raw)
    assert errors == []


def test_self_loop_is_self_loop() -> None:
    raw = _graph([_node("a")], [_edge("e1", "a", "main", "a")])
    _, errors = _validate(raw)
    assert _codes(errors) == ["self_loop"]
    assert errors[0].edge_id == "e1"


# ---- edge ids --------------------------------------------------------------------------


def test_duplicate_edge_id_is_reported() -> None:
    raw = _graph(
        [_node("a"), _node("b"), _node("c")],
        [_edge("e1", "a", "main", "b"), _edge("e1", "b", "main", "c")],
    )
    _, errors = _validate(raw)
    assert _codes(errors) == ["duplicate_edge_id"]
    assert errors[0].path == "/edges/1/id"


# ---- rule 6: cycles --------------------------------------------------------------------


def test_cycle_reports_each_node_on_it_and_not_downstream_nodes() -> None:
    raw = _graph(
        [_node("a"), _node("b"), _node("c"), _node("d")],
        [
            _edge("e1", "a", "main", "b"),
            _edge("e2", "b", "main", "c"),
            _edge("e3", "c", "main", "a"),
            _edge("e4", "c", "alt", "d"),
        ],
    )
    _, errors = _validate(raw)
    cycles = _only(errors, "cycle")
    assert sorted(e.node_key or "" for e in cycles) == ["a", "b", "c"]
    assert [e.path for e in cycles] == ["/nodes/0", "/nodes/1", "/nodes/2"]
    assert _codes(errors) == ["cycle", "cycle", "cycle"]


def test_two_node_cycle() -> None:
    raw = _graph(
        [_node("a"), _node("b")],
        [_edge("e1", "a", "main", "b"), _edge("e2", "b", "main", "a")],
    )
    _, errors = _validate(raw)
    assert sorted(e.node_key or "" for e in _only(errors, "cycle")) == ["a", "b"]


def test_diamond_without_cycle_is_valid() -> None:
    raw = _graph(
        [_node("a"), _node("b"), _node("c"), _node("d")],
        [
            _edge("e1", "a", "main", "b"),
            _edge("e2", "a", "alt", "c"),
            _edge("e3", "b", "main", "d"),
            _edge("e4", "c", "main", "d"),
        ],
    )
    _, errors = _validate(raw)
    assert errors == []


def test_cycle_detection_ignores_edges_to_unknown_nodes() -> None:
    raw = _graph([_node("a")], [_edge("e1", "a", "main", "ghost")])
    _, errors = _validate(raw)
    assert _codes(errors) == ["unknown_node"]


def test_long_chain_does_not_exhaust_recursion() -> None:
    nodes = [_node(f"n{i}") for i in range(100)]
    edges = [_edge(f"e{i}", f"n{i}", "main", f"n{i + 1}") for i in range(99)]
    edges.append(_edge("back", "n99", "main", "n0"))
    _, errors = _validate(_graph(nodes, edges))
    assert len(_only(errors, "cycle")) == 100


# ---- all errors together ---------------------------------------------------------------


def test_several_different_errors_are_all_returned_together() -> None:
    raw = _graph(
        [
            _node("Bad-Key"),
            _node("a"),
            _node("a"),
            _node("c", type="nope"),
            {**_node("d"), "config": {"n": "x"}},
        ],
        [
            _edge("e1", "a", "main", "missing"),
            _edge("e2", "a", "bogus", "a"),
            _edge("e3", "a", "main", "a"),
            _edge("e3", "d", "main", "d"),
        ],
    )
    graph, errors = _validate(raw)
    assert graph is None
    codes = set(_codes(errors))
    assert {
        "invalid_key",
        "duplicate_key",
        "unknown_node_type",
        "invalid_config",
        "unknown_node",
        "invalid_port",
        "self_loop",
        "duplicate_edge_id",
    } <= codes
    by_edge = {e.edge_id for e in errors if e.edge_id is not None}
    assert {"e1", "e2", "e3"} <= by_edge
    assert any(e.path == "/nodes/4/config/n" and e.node_key == "d" for e in errors)


# ---- rule 7: templates and references (with a fake analyzer) ----------------------------


class _FakeAnalyzer:
    """Finds dotted `steps.x...` and `trigger...` references with a regex. Any expression
    containing BAD does not parse."""

    def references(self, expr: str) -> set[tuple[str, ...]]:
        if "BAD" in expr:
            raise ExpressionSyntaxError("Unexpected token")
        return {
            tuple(match.split("."))
            for match in re.findall(r"\b(?:steps|trigger)\b(?:\.[a-z0-9_]+)*", expr)
        }


def _validate_rule7(raw: object) -> tuple[Graph | None, list[GraphError]]:
    return validate_graph(raw, CATALOG, raw_size_bytes=_size(raw), analyzer=_FakeAnalyzer())


def _templated(key: str, config: dict[str, Any], type: str = "echo") -> dict[str, Any]:
    return {"key": key, "type": type, "type_version": 1, "config": config}


def _chain_with(reference_config: dict[str, Any]) -> dict[str, Any]:
    """a -> b, a -> c; b holds the config under test, c is a sibling of b."""
    return _graph(
        [_node("a"), _templated("b", {"n": 1, **reference_config}), _node("c")],
        [_edge("e1", "a", "main", "b"), _edge("e2", "a", "main", "c")],
    )


def test_reference_to_an_ancestor_is_valid() -> None:
    graph, errors = _validate_rule7(_chain_with({"params": {"x": "{{ steps.a.output }}"}}))

    assert errors == []
    assert graph is not None


def test_reference_to_a_sibling_is_template_non_ancestor_at_the_field() -> None:
    _, errors = _validate_rule7(_chain_with({"params": {"x": "v={{ steps.c.output }}"}}))

    assert _codes(errors) == ["template_non_ancestor"]
    assert errors[0].path == "/nodes/1/config/params/x"
    assert errors[0].node_key == "b"


def test_reference_to_the_node_itself_is_not_an_ancestor() -> None:
    _, errors = _validate_rule7(_chain_with({"params": {"x": "{{ steps.b.output }}"}}))

    assert _codes(errors) == ["template_non_ancestor"]


def test_ancestors_are_transitive() -> None:
    raw = _graph(
        [_node("a"), _node("b"), _templated("c", {"n": 1, "x": "{{ steps.a.output }}"})],
        [_edge("e1", "a", "main", "b"), _edge("e2", "b", "main", "c")],
    )

    _, errors = _validate_rule7(raw)

    assert errors == []


def test_descendants_are_not_ancestors() -> None:
    raw = _graph(
        [_templated("a", {"n": 1, "x": "{{ steps.b.output }}"}), _node("b")],
        [_edge("e1", "a", "main", "b")],
    )

    _, errors = _validate_rule7(raw)

    assert _codes(errors) == ["template_non_ancestor"]


def test_unknown_step_key_is_template_unknown_step() -> None:
    _, errors = _validate_rule7(_chain_with({"x": "{{ steps.ghost.output }}"}))

    assert _codes(errors) == ["template_unknown_step"]
    assert errors[0].path == "/nodes/1/config/x"


def test_bare_steps_reference_must_name_a_key() -> None:
    _, errors = _validate_rule7(_chain_with({"x": "{{ steps }}"}))

    assert _codes(errors) == ["template_unknown_step"]


def test_trigger_references_are_always_allowed() -> None:
    _, errors = _validate_rule7(_chain_with({"x": "{{ trigger.payload.id }}"}))

    assert errors == []


def test_other_roots_are_template_unknown_root() -> None:
    raw = _graph([_templated("a", {"n": 1, "x": "{{ 'a' & stuff.value }}"})])

    class _Analyzer:
        def references(self, expr: str) -> set[tuple[str, ...]]:
            return {("stuff", "value")}

    _, errors = validate_graph(raw, CATALOG, raw_size_bytes=_size(raw), analyzer=_Analyzer())

    assert _codes(errors) == ["template_unknown_root"]


def test_template_syntax_error_points_at_the_field() -> None:
    _, errors = _validate_rule7(_chain_with({"x": "oops {{ steps.a.output"}))

    assert _codes(errors) == ["template_syntax"]
    assert errors[0].path == "/nodes/1/config/x"
    assert errors[0].node_key == "b"


def test_expression_syntax_error_in_a_template_points_at_the_field() -> None:
    _, errors = _validate_rule7(_chain_with({"x": "{{ BAD }}"}))

    assert _codes(errors) == ["expression_syntax"]
    assert errors[0].path == "/nodes/1/config/x"


def test_expression_field_is_parsed_and_reference_checked_not_scanned_for_braces() -> None:
    raw = _graph(
        [
            _node("a"),
            _templated("b", {"n": 1, "expr": "steps.c.output"}, type="exprecho"),
            _node("c"),
        ],
        [_edge("e1", "a", "main", "b"), _edge("e2", "a", "main", "c")],
    )

    _, errors = _validate_rule7(raw)

    assert _codes(errors) == ["template_non_ancestor"]
    assert errors[0].path == "/nodes/1/config/expr"


def test_expression_field_syntax_error_is_expression_syntax() -> None:
    raw = _graph(
        [_node("a"), _templated("b", {"n": 1, "expr": "BAD + 1"}, type="exprecho")],
        [_edge("e1", "a", "main", "b")],
    )

    _, errors = _validate_rule7(raw)

    assert _codes(errors) == ["expression_syntax"]
    assert errors[0].path == "/nodes/1/config/expr"


def test_braces_in_an_expression_field_are_not_templates() -> None:
    raw = _graph(
        [_node("a"), _templated("b", {"n": 1, "expr": '"{{ not a template"'}, type="exprecho")],
        [_edge("e1", "a", "main", "b")],
    )

    _, errors = _validate_rule7(raw)

    assert errors == []


def test_rule_7_is_skipped_without_an_analyzer() -> None:
    raw = _chain_with({"x": "{{ steps.c.output }} {{ BAD"})

    _, errors = _validate(raw)

    assert errors == []


def test_rule_7_errors_come_back_with_the_other_errors() -> None:
    raw = _graph(
        [_node("a"), _templated("b", {"n": 1, "x": "{{ steps.c.output }}"}), _node("c")],
        [_edge("e1", "a", "main", "b"), _edge("e2", "a", "main", "b")],
    )

    _, errors = _validate_rule7(raw)

    assert sorted(_codes(errors)) == ["duplicate_edge", "template_non_ancestor"]
