"""Reference extraction for save-time validation (spec: "Graph model", rule 7).

Walks the jsonata-python parse tree to find the paths an expression reads from its input.
Walking the tree, not matching text, means `"steps"` inside a string literal, a variable
`$steps`, and a function call are never mistaken for references.

Context matters. A name is a reference only when it is evaluated against the input document.
Inside a predicate (`items[status = "ok"]`), a path step after the first, a sort or group
clause, or a transform, names are relative to the item at hand, so they are not references.
Lambda bodies keep the input of the place the lambda was written, so they count as root
context, as jsonata-js does.
"""

from typing import Any

from autoworkflows.domain.templates import ExpressionSyntaxError
from autoworkflows.infra.expressions import ExpressionError, Expressions

Reference = tuple[str, ...]

# Attributes of parse nodes whose children are evaluated in the same context as the node.
_SAME_CONTEXT_ATTRIBUTES = (
    "lhs",
    "rhs",
    "condition",
    "then",
    "_else",
    "expressions",
    "expression",
    "arguments",
    "body",
    "procedure",
)


class JsonataReferences:
    """Implements the domain ExpressionAnalyzer protocol on top of Expressions."""

    def __init__(self, expressions: Expressions) -> None:
        self._expressions = expressions

    def references(self, expr: str) -> set[Reference]:
        try:
            parsed = self._expressions.parse(expr)
        except ExpressionError as exc:
            raise ExpressionSyntaxError(exc.message, code=exc.code) from exc
        found: set[Reference] = set()
        _walk(parsed.ast, root=True, found=found)
        return found


def _walk(node: Any, *, root: bool, found: set[Reference]) -> None:
    if node is None:
        return
    if isinstance(node, list):
        for child in node:
            _walk(child, root=root, found=found)
        return

    kind = getattr(node, "type", None)
    if kind == "path":
        _walk_path(node, root=root, found=found)
    elif kind == "unary" and getattr(node, "value", None) == "{":
        _walk_object(node, root=root, found=found)
    elif kind == "sort" or kind == "transform":
        # Sort terms and transform bodies run against each item, not the input document.
        for attribute in ("lhs", "terms", "pattern", "update", "delete"):
            _walk(getattr(node, attribute, None), root=False, found=found)
        return
    else:
        for attribute in _SAME_CONTEXT_ATTRIBUTES:
            _walk(getattr(node, attribute, None), root=root, found=found)


def _walk_path(node: Any, *, root: bool, found: set[Reference]) -> None:
    steps: list[Any] = list(getattr(node, "steps", None) or [])
    start = 0
    names: list[str] = []

    if root and steps:
        head = steps[0]
        if _is_input_variable(head):
            start = 1  # `$.steps.x` reads the input document too
            root_path = True
        else:
            root_path = getattr(head, "type", None) == "name"
    else:
        root_path = False

    index = start
    if root_path:
        while index < len(steps) and getattr(steps[index], "type", None) == "name":
            step = steps[index]
            names.append(str(step.value))
            _walk_stages(step, found)
            index += 1
        if names:
            found.add(tuple(names))
    elif steps and not _is_input_variable(steps[0]):
        # A non-name head such as `(expr).x` or `$f(...).x` keeps the context of the path.
        _walk(steps[0], root=root, found=found)
        _walk_stages(steps[0], found)
        index = 1

    for step in steps[index:]:
        if getattr(step, "type", None) != "name":
            _walk(step, root=False, found=found)
        _walk_stages(step, found)
    _walk_group(getattr(node, "group", None), found)


def _is_input_variable(node: Any) -> bool:
    return getattr(node, "type", None) == "variable" and getattr(node, "value", None) == ""


def _walk_stages(step: Any, found: set[Reference]) -> None:
    """Predicates and index filters on a step are evaluated per item."""
    for stage in getattr(step, "stages", None) or []:
        _walk(getattr(stage, "expr", None), root=False, found=found)


def _walk_group(group: Any, found: set[Reference]) -> None:
    """A `{key: value}` group applied to a path runs per item."""
    if group is None:
        return
    for key, value in getattr(group, "lhs_object", None) or []:
        _walk_key(key, root=False, found=found)
        _walk(value, root=False, found=found)


def _walk_object(node: Any, *, root: bool, found: set[Reference]) -> None:
    for key, value in getattr(node, "lhs_object", None) or []:
        _walk_key(key, root=root, found=found)
        _walk(value, root=root, found=found)


def _walk_key(key: Any, *, root: bool, found: set[Reference]) -> None:
    """A plain name used as an object key (`{steps: 1}`) is a label, not a reference."""
    if _is_plain_name(key):
        return
    _walk(key, root=root, found=found)


def _is_plain_name(node: Any) -> bool:
    if getattr(node, "type", None) == "name":
        return True
    if getattr(node, "type", None) != "path":
        return False
    steps = list(getattr(node, "steps", None) or [])
    return bool(steps) and all(
        getattr(step, "type", None) == "name" and not getattr(step, "stages", None)
        for step in steps
    )
