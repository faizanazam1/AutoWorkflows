"""Reference extraction over the JSONata parse tree. No database."""

from collections.abc import Iterator

import pytest

from autoworkflows.domain.templates import ExpressionSyntaxError
from autoworkflows.infra.expression_references import JsonataReferences
from autoworkflows.infra.expressions import Expressions


@pytest.fixture
def references() -> Iterator[JsonataReferences]:
    pool = Expressions()
    yield JsonataReferences(pool)
    pool.close()


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("steps.fetch.output.items[0].name", {("steps", "fetch", "output", "items", "name")}),
        ("trigger.x", {("trigger", "x")}),
        ("steps", {("steps",)}),
        ('{"a": steps.b.output}', {("steps", "b", "output")}),
        ("$string(steps.a)", {("steps", "a")}),
        ('steps.a.output[status="ok"].x', {("steps", "a", "output", "x")}),
        ("steps.a.output[steps.z = 1]", {("steps", "a", "output")}),
        (
            "$map(steps.a.output, function($v){ $v.x & trigger.y })",
            {("steps", "a", "output"), ("trigger", "y")},
        ),
        ("steps.a^(>x)", {("steps", "a")}),
        ("steps.a.(x)", {("steps", "a")}),
        ("(steps.a.output; $y := 2)", {("steps", "a", "output")}),
        ("trigger.x ? steps.a.output : 2", {("trigger", "x"), ("steps", "a", "output")}),
        ("[steps.a]", {("steps", "a")}),
        ("$.steps.q.output", {("steps", "q", "output")}),
        ("$x", set()),
        ('"steps.fake"', set()),
        ('{steps: 1, "trigger": 2}', set()),
        ('steps.a ~> |$|{"x": 1}|', {("steps", "a")}),
        ("foo.bar", {("foo", "bar")}),
        ('steps.a.output ?? "d"', {("steps", "a", "output")}),
        ("$sum(steps.a.output.amount)", {("steps", "a", "output", "amount")}),
        # Inside a group, the input is each item, so `trigger` there is an item field.
        ("steps.a{ key: trigger.z }", {("steps", "a")}),
    ],
)
def test_references_are_the_root_paths_read_from_the_input(
    references: JsonataReferences, expr: str, expected: set[tuple[str, ...]]
) -> None:
    assert references.references(expr) == expected


def test_syntax_error_is_expression_syntax(references: JsonataReferences) -> None:
    with pytest.raises(ExpressionSyntaxError) as raised:
        references.references("steps.")

    assert raised.value.code == "expression_syntax"


def test_guillemets_are_unsupported_feature(references: JsonataReferences) -> None:
    with pytest.raises(ExpressionSyntaxError) as raised:
        references.references("«steps.a»")

    assert raised.value.code == "unsupported_feature"


def test_backreference_regex_is_unsupported_feature(references: JsonataReferences) -> None:
    with pytest.raises(ExpressionSyntaxError) as raised:
        references.references(r'$match("aa", /(a)\1/)')

    assert raised.value.code == "unsupported_feature"
