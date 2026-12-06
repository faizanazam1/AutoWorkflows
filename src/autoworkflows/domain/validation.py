"""Graph validation at save time (spec: "Graph model, Edge states and trigger rules").

validate_graph runs every rule and returns every error together, each pointing at the Node or
Edge at fault. It is pure: the Node catalog is passed in, and nothing touches I/O or time.

Rules implemented here:
  shape      pydantic shape errors                                    -> invalid_shape
  9          JSON size <= 512 KB                                      -> graph_too_large
  1          1..100 Nodes (and at most the Workspace's Node quota)    -> node_count, node_quota
  2          key pattern and uniqueness                               -> invalid_key, duplicate_key
  3          known (type, type_version) and valid config              -> unknown_node_type,
                                                                       invalid_config
  4          Edges target existing Nodes from a valid port            -> unknown_node, invalid_port
  5          no duplicate Edges, no self-loops                        -> duplicate_edge, self_loop
  6          acyclic                                                  -> cycle
  (extra)    Edge ids unique                                          -> duplicate_edge_id

  7          Templates and expressions parse; references are          -> template_syntax,
             trigger.* or ancestor Steps (only when an analyzer       expression_syntax,
             is given)                                                template_unknown_root,
                                                                      template_unknown_step,
                                                                      template_non_ancestor

Rule 8 (Body Workflows) needs the Workspace's other Workflows and is added in a later ticket
after rule 7 in validate_graph.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol, cast

from pydantic import ValidationError

from autoworkflows.domain.graph import ERROR_PORT, EdgeSpec, Graph, NodeSpec
from autoworkflows.domain.templates import (
    ExpressionAnalyzer,
    ExpressionSyntaxError,
    TemplateSyntaxError,
    find_templates,
    parse_template,
)

MAX_GRAPH_BYTES = 512 * 1024
MIN_NODES = 1
MAX_NODES = 100
KEY_PATTERN = re.compile(r"^[a-z0-9_]{1,40}$")
TRIGGER_ROOT = "trigger"
STEPS_ROOT = "steps"


class NodeTypeInfo(Protocol):
    """What validation needs to know about one Node type version."""

    @property
    def ports(self) -> tuple[str, ...]: ...

    @property
    def expression_fields(self) -> tuple[str, ...]:
        """JSON pointers (relative to config) of fields holding a raw JSONata Expression."""
        ...

    @property
    def local_expression_roots(self) -> Mapping[str, str]:
        """Expression fields evaluated against the Node's own data: pointer -> that data's root."""
        ...

    @property
    def body_workflow_fields(self) -> tuple[str, ...]:
        """JSON pointers of config fields holding a Body Workflow id (ADR-0009)."""
        ...

    def validate_config(self, config: dict[str, Any]) -> list[tuple[str, str, str]]:
        """Return (path, code, message) per config error. Path is a JSON pointer relative to
        the config object: "" for the config root, "/field/sub" otherwise."""
        ...


class NodeCatalog(Protocol):
    def lookup(self, type: str, version: int) -> NodeTypeInfo | None: ...


@dataclass(frozen=True)
class GraphError:
    path: str
    code: str
    message: str
    node_key: str | None = None
    edge_id: str | None = None

    def to_dict(self) -> dict[str, str]:
        out = {"path": self.path, "code": self.code, "message": self.message}
        if self.node_key is not None:
            out["node_key"] = self.node_key
        if self.edge_id is not None:
            out["edge_id"] = self.edge_id
        return out


def validate_graph(
    raw: object,
    catalog: NodeCatalog,
    *,
    raw_size_bytes: int,
    analyzer: ExpressionAnalyzer | None = None,
    node_quota: int = MAX_NODES,
) -> tuple[Graph | None, list[GraphError]]:
    """Validate a submitted graph. Returns (graph, errors).

    The graph is returned only when there are no errors. An unparseable graph returns None
    with its shape errors, and no semantic rule runs on it. Rule 7 runs only when an analyzer
    is given, because reference extraction needs the expression language. `node_quota` is the
    Workspace's Nodes-per-Workflow limit (spec quota table); it never raises the rule 1 cap.
    """
    errors: list[GraphError] = []
    if raw_size_bytes > MAX_GRAPH_BYTES:
        errors.append(
            GraphError(
                path="",
                code="graph_too_large",
                message=f"Graph JSON is {raw_size_bytes} bytes; the limit is {MAX_GRAPH_BYTES}",
            )
        )

    try:
        graph = Graph.model_validate(raw)
    except ValidationError as exc:
        errors.extend(_shape_errors(raw, exc))
        return None, errors

    errors.extend(_check_node_count(graph, node_quota))
    keys, key_errors = _check_keys(graph)
    errors.extend(key_errors)
    infos, config_errors = _check_node_types_and_configs(graph, catalog)
    errors.extend(config_errors)
    errors.extend(_check_edges(graph, keys, infos))
    errors.extend(_check_acyclic(graph, keys))
    if analyzer is not None:
        errors.extend(_check_templates(graph, keys, catalog, analyzer))
    # TODO(body workflows, ticket 8): Body Workflow existence, reference cycles and depth.

    return (graph if not errors else None), errors


# ---- shape -----------------------------------------------------------------------------


def _escape_pointer_part(part: object) -> str:
    return str(part).replace("~", "~0").replace("/", "~1")


def _pointer(loc: Sequence[object]) -> str:
    return "".join(f"/{_escape_pointer_part(part)}" for part in loc)


def _raw_item(raw: object, collection: str, index: int) -> dict[str, Any] | None:
    """The index-th element of raw[collection] if it is an object, else None."""
    if not isinstance(raw, dict):
        return None
    items = cast("dict[str, object]", raw).get(collection)
    if not isinstance(items, list):
        return None
    elements = cast("list[object]", items)
    if index >= len(elements):
        return None
    element = elements[index]
    return cast("dict[str, Any]", element) if isinstance(element, dict) else None


def _shape_errors(raw: object, exc: ValidationError) -> list[GraphError]:
    out: list[GraphError] = []
    for err in exc.errors():
        loc: tuple[object, ...] = tuple(err["loc"])
        node_key: str | None = None
        edge_id: str | None = None
        if len(loc) >= 2 and isinstance(loc[1], int):
            if loc[0] == "nodes":
                item = _raw_item(raw, "nodes", loc[1])
                if item is not None and isinstance(item.get("key"), str):
                    node_key = item["key"]
            elif loc[0] == "edges":
                item = _raw_item(raw, "edges", loc[1])
                if item is not None and isinstance(item.get("id"), str):
                    edge_id = item["id"]
        out.append(
            GraphError(
                path=_pointer(loc),
                code="invalid_shape",
                message=str(err["msg"]),
                node_key=node_key,
                edge_id=edge_id,
            )
        )
    return out


# ---- rules 1, 2, 3 ---------------------------------------------------------------------


def _check_node_count(graph: Graph, node_quota: int) -> list[GraphError]:
    count = len(graph.nodes)
    if not MIN_NODES <= count <= MAX_NODES:
        return [
            GraphError(
                path="/nodes",
                code="node_count",
                message=f"A graph needs {MIN_NODES}-{MAX_NODES} nodes; it has {count}",
            )
        ]
    if count > node_quota:
        return [
            GraphError(
                path="/nodes",
                code="node_quota",
                message=f"This Workspace allows {node_quota} nodes per workflow; it has {count}",
            )
        ]
    return []


def _check_keys(graph: Graph) -> tuple[set[str], list[GraphError]]:
    """Rule 2. Returns the set of keys (all occurrences) and the errors."""
    errors: list[GraphError] = []
    seen: set[str] = set()
    for index, node in enumerate(graph.nodes):
        if not KEY_PATTERN.match(node.key):
            errors.append(
                GraphError(
                    path=f"/nodes/{index}/key",
                    code="invalid_key",
                    message=f"Key {node.key!r} must match [a-z0-9_]{{1,40}}",
                    node_key=node.key,
                )
            )
        if node.key in seen:
            errors.append(
                GraphError(
                    path=f"/nodes/{index}/key",
                    code="duplicate_key",
                    message=f"Key {node.key!r} is already used by another node",
                    node_key=node.key,
                )
            )
        seen.add(node.key)
    return seen, errors


def _check_node_types_and_configs(
    graph: Graph, catalog: NodeCatalog
) -> tuple[dict[str, NodeTypeInfo], list[GraphError]]:
    """Rule 3. Returns the type info for the first node of each key that has a known type."""
    errors: list[GraphError] = []
    infos: dict[str, NodeTypeInfo] = {}
    for index, node in enumerate(graph.nodes):
        info = catalog.lookup(node.type, node.type_version)
        if info is None:
            errors.append(
                GraphError(
                    path=f"/nodes/{index}/type",
                    code="unknown_node_type",
                    message=f"Unknown node type {node.type!r} version {node.type_version}",
                    node_key=node.key,
                )
            )
            continue
        if node.key not in infos:
            infos[node.key] = info
        for sub_path, _code, message in info.validate_config(node.config):
            errors.append(
                GraphError(
                    path=f"/nodes/{index}/config{sub_path}",
                    code="invalid_config",
                    message=message,
                    node_key=node.key,
                )
            )
    return infos, errors


# ---- rules 4, 5 and edge ids -----------------------------------------------------------


def _check_edges(graph: Graph, keys: set[str], infos: dict[str, NodeTypeInfo]) -> list[GraphError]:
    errors: list[GraphError] = []
    seen_ids: set[str] = set()
    seen_triples: set[tuple[str, str, str]] = set()
    for index, edge in enumerate(graph.edges):
        errors.extend(_edge_errors(index, edge, keys, infos, seen_ids, seen_triples))
        seen_ids.add(edge.id)
        seen_triples.add((edge.from_, edge.port, edge.to))
    return errors


def _edge_errors(
    index: int,
    edge: EdgeSpec,
    keys: set[str],
    infos: dict[str, NodeTypeInfo],
    seen_ids: set[str],
    seen_triples: set[tuple[str, str, str]],
) -> list[GraphError]:
    errors: list[GraphError] = []
    base = f"/edges/{index}"

    if edge.id in seen_ids:
        errors.append(
            GraphError(
                path=f"{base}/id",
                code="duplicate_edge_id",
                message=f"Edge id {edge.id!r} is already used by another edge",
                edge_id=edge.id,
            )
        )

    if edge.from_ not in keys:
        errors.append(
            GraphError(
                path=f"{base}/from",
                code="unknown_node",
                message=f"Edge source {edge.from_!r} is not a node key",
                edge_id=edge.id,
            )
        )
    if edge.to not in keys:
        errors.append(
            GraphError(
                path=f"{base}/to",
                code="unknown_node",
                message=f"Edge target {edge.to!r} is not a node key",
                edge_id=edge.id,
            )
        )

    source_info = infos.get(edge.from_)
    if source_info is not None and edge.port != ERROR_PORT and edge.port not in source_info.ports:
        errors.append(
            GraphError(
                path=f"{base}/port",
                code="invalid_port",
                message=(
                    f"Node {edge.from_!r} has no port {edge.port!r}; "
                    f"its ports are {', '.join(source_info.ports + (ERROR_PORT,))}"
                ),
                edge_id=edge.id,
            )
        )

    if edge.from_ == edge.to:
        errors.append(
            GraphError(
                path=base,
                code="self_loop",
                message=f"Edge {edge.id!r} connects node {edge.from_!r} to itself",
                edge_id=edge.id,
            )
        )

    if (edge.from_, edge.port, edge.to) in seen_triples:
        errors.append(
            GraphError(
                path=base,
                code="duplicate_edge",
                message=(
                    f"An edge from {edge.from_!r} port {edge.port!r} to {edge.to!r} already exists"
                ),
                edge_id=edge.id,
            )
        )
    return errors


# ---- rule 6 ----------------------------------------------------------------------------


def _check_acyclic(graph: Graph, keys: set[str]) -> list[GraphError]:
    """Rule 6. Reports every node that lies on a cycle (self-loops are rule 5's job)."""
    adjacency: dict[str, list[str]] = {key: [] for key in keys}
    for edge in graph.edges:
        if edge.from_ in keys and edge.to in keys and edge.from_ != edge.to:
            adjacency[edge.from_].append(edge.to)

    cyclic = _keys_on_cycles(list(keys), adjacency)
    errors: list[GraphError] = []
    for index, node in enumerate(graph.nodes):
        if node.key in cyclic:
            errors.append(_cycle_error(index, node))
    return errors


def _cycle_error(index: int, node: NodeSpec) -> GraphError:
    return GraphError(
        path=f"/nodes/{index}",
        code="cycle",
        message=f"Node {node.key!r} is part of a cycle",
        node_key=node.key,
    )


# ---- rule 7 ----------------------------------------------------------------------------


def _check_templates(
    graph: Graph, keys: set[str], catalog: NodeCatalog, analyzer: ExpressionAnalyzer
) -> list[GraphError]:
    """Rule 7. Every Template and expression parses, and every reference names trigger.* or
    the Step key of an ancestor Node (an Edge path leads from the ancestor to the node)."""
    ancestors = _ancestors(graph, keys)
    errors: list[GraphError] = []
    for index, node in enumerate(graph.nodes):
        info = catalog.lookup(node.type, node.type_version)
        expression_fields = info.expression_fields if info is not None else ()
        local_roots: Mapping[str, str] = info.local_expression_roots if info is not None else {}
        base = f"/nodes/{index}/config"
        check = _NodeReferenceCheck(node.key, keys, ancestors.get(node.key, set()), analyzer)

        for pointer, text in find_templates(node.config):
            if pointer in expression_fields:
                continue
            path = base + pointer
            try:
                template = parse_template(text)
            except TemplateSyntaxError as exc:
                errors.append(_graph_error(path, "template_syntax", str(exc), node.key))
                continue
            for placeholder in template.placeholders:
                errors.extend(check.expression(placeholder.expression, path))

        for pointer in expression_fields:
            value = _value_at(node.config, pointer)
            if isinstance(value, str):
                errors.extend(
                    check.expression(value, base + pointer, local_root=local_roots.get(pointer))
                )
    return errors


class _NodeReferenceCheck:
    def __init__(
        self, node_key: str, keys: set[str], ancestor_keys: set[str], analyzer: ExpressionAnalyzer
    ) -> None:
        self._node_key = node_key
        self._keys = keys
        self._ancestors = ancestor_keys
        self._analyzer = analyzer

    def expression(self, expr: str, path: str, local_root: str | None = None) -> list[GraphError]:
        try:
            references = self._analyzer.references(expr)
        except ExpressionSyntaxError as exc:
            return [_graph_error(path, exc.code, str(exc), self._node_key)]

        errors: list[GraphError] = []
        for reference in sorted(references):
            if local_root is not None:
                # Evaluated against the Node's own data: only that root exists here.
                if (reference[0] if reference else None) != local_root:
                    errors.append(
                        _graph_error(
                            path,
                            "template_unknown_root",
                            f"Reference {'.'.join(reference)!r} must start with {local_root!r}",
                            self._node_key,
                        )
                    )
                continue
            error = self._reference_error(reference, path)
            if error is not None:
                errors.append(error)
        return errors

    def _reference_error(self, reference: tuple[str, ...], path: str) -> GraphError | None:
        root = reference[0] if reference else None
        if root == TRIGGER_ROOT:
            return None
        if root != STEPS_ROOT:
            return _graph_error(
                path,
                "template_unknown_root",
                f"Reference {'.'.join(reference)!r} must start with 'trigger' or 'steps'",
                self._node_key,
            )
        if len(reference) < 2:
            return _graph_error(
                path,
                "template_unknown_step",
                "A reference to 'steps' must name a step key, as in steps.<key>.output",
                self._node_key,
            )
        step_key = reference[1]
        if step_key not in self._keys:
            return _graph_error(
                path,
                "template_unknown_step",
                f"No node has the key {step_key!r}",
                self._node_key,
            )
        if step_key not in self._ancestors:
            return _graph_error(
                path,
                "template_non_ancestor",
                f"Node {step_key!r} is not an ancestor of this node, so it cannot be referenced",
                self._node_key,
            )
        return None


def _graph_error(path: str, code: str, message: str, node_key: str) -> GraphError:
    return GraphError(path=path, code=code, message=message, node_key=node_key)


def _ancestors(graph: Graph, keys: set[str]) -> dict[str, set[str]]:
    """For each key, every key with a path of Edges leading to it (transitively)."""
    parents: dict[str, list[str]] = {key: [] for key in keys}
    for edge in graph.edges:
        if edge.from_ in keys and edge.to in keys:
            parents[edge.to].append(edge.from_)

    result: dict[str, set[str]] = {}
    for key in keys:
        seen: set[str] = set()
        frontier = list(parents[key])
        while frontier:
            current = frontier.pop()
            if current in seen:
                continue
            seen.add(current)
            frontier.extend(parents[current])
        result[key] = seen
    return result


def _value_at(config: dict[str, Any], pointer: str) -> object:
    """The value at a JSON pointer, or None when the pointer does not resolve."""
    value: object = config
    for raw_part in pointer.split("/")[1:]:
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict):
            value = cast("dict[str, object]", value).get(part)
        elif isinstance(value, list):
            items = cast("list[object]", value)
            value = items[int(part)] if part.isdigit() and int(part) < len(items) else None
        else:
            return None
    return value


def _keys_on_cycles(nodes: list[str], adjacency: dict[str, list[str]]) -> set[str]:
    """Tarjan's strongly connected components, iterative so large graphs cannot exhaust the
    recursion limit. A component with more than one member is a cycle."""
    index_of: dict[str, int] = {}
    lowlink: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    cyclic: set[str] = set()
    counter = 0

    for root in nodes:
        if root in index_of:
            continue
        index_of[root] = lowlink[root] = counter
        counter += 1
        stack.append(root)
        on_stack.add(root)
        work: list[tuple[str, int]] = [(root, 0)]
        while work:
            node, next_child = work[-1]
            children = adjacency[node]
            if next_child < len(children):
                work[-1] = (node, next_child + 1)
                child = children[next_child]
                if child not in index_of:
                    index_of[child] = lowlink[child] = counter
                    counter += 1
                    stack.append(child)
                    on_stack.add(child)
                    work.append((child, 0))
                elif child in on_stack:
                    lowlink[node] = min(lowlink[node], index_of[child])
                continue

            work.pop()
            if work:
                parent = work[-1][0]
                lowlink[parent] = min(lowlink[parent], lowlink[node])
            if lowlink[node] == index_of[node]:
                component: list[str] = []
                while True:
                    member = stack.pop()
                    on_stack.discard(member)
                    component.append(member)
                    if member == node:
                        break
                if len(component) > 1:
                    cyclic.update(component)
    return cyclic
