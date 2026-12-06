"""Template resolution at run time. No database."""

from collections.abc import Iterator
from typing import Any

import pytest

from autoworkflows.domain.expression_data import build_expression_data
from autoworkflows.infra.expressions import Expressions
from autoworkflows.infra.templates import TemplateError, resolve_config

TRIGGER = {"n": 5, "obj": {"a": 1}, "flag": True, "nothing": None, "items": [1, 2]}


@pytest.fixture
def expressions() -> Iterator[Expressions]:
    pool = Expressions()
    yield pool
    pool.close()


def _data(step_outputs: dict[str, Any] | None = None, keys: tuple[str, ...] = ()) -> dict[str, Any]:
    return build_expression_data(TRIGGER, step_outputs or {}, keys)


async def _resolve(
    expressions: Expressions, config: Any, data: dict[str, Any] | None = None, **kwargs: Any
) -> Any:
    return await resolve_config(config, data or _data(), expressions, **kwargs)


# ---- whole-field templates keep the JSON type ---------------------------------------


@pytest.mark.parametrize(
    ("expr", "expected"),
    [
        ("trigger.n", 5),
        ("trigger.obj", {"a": 1}),
        ("trigger.flag", True),
        ("trigger.nothing", None),
        ("trigger.items", [1, 2]),
    ],
)
async def test_whole_field_keeps_the_json_type(
    expressions: Expressions, expr: str, expected: Any
) -> None:
    resolved = await _resolve(expressions, {"v": "{{ " + expr + " }}"})

    assert resolved == {"v": expected}
    assert type(resolved["v"]) is type(expected)


async def test_whole_field_undefined_becomes_null(expressions: Expressions) -> None:
    resolved = await _resolve(expressions, {"v": "{{ trigger.absent }}"})

    assert resolved == {"v": None}


async def test_whole_field_tolerates_surrounding_whitespace(expressions: Expressions) -> None:
    resolved = await _resolve(expressions, {"v": "  {{ trigger.n }}  "})

    assert resolved == {"v": 5}


# ---- interpolation -------------------------------------------------------------------


async def test_interpolation_uses_json_spelling_for_numbers_and_bools(
    expressions: Expressions,
) -> None:
    resolved = await _resolve(
        expressions, {"v": "n={{ trigger.n }} flag={{ trigger.flag }} f={{ 1.5 }}"}
    )

    assert resolved == {"v": "n=5 flag=true f=1.5"}


async def test_interpolation_turns_null_into_empty_text(expressions: Expressions) -> None:
    resolved = await _resolve(expressions, {"v": "[{{ trigger.nothing }}]"})

    assert resolved == {"v": "[]"}


async def test_interpolation_turns_objects_and_arrays_into_compact_json(
    expressions: Expressions,
) -> None:
    resolved = await _resolve(expressions, {"v": "o={{ trigger.obj }} a={{ trigger.items }}"})

    assert resolved == {"v": 'o={"a":1} a=[1,2]'}


async def test_interpolation_keeps_strings_unquoted(expressions: Expressions) -> None:
    data = _data({"fetch": "hello"}, ("fetch",))
    resolved = await _resolve(expressions, {"v": "say {{ steps.fetch.output }}!"}, data)

    assert resolved == {"v": "say hello!"}


async def test_undefined_in_interpolation_is_template_undefined_naming_the_path(
    expressions: Expressions,
) -> None:
    with pytest.raises(TemplateError) as raised:
        await _resolve(expressions, {"params": {"msg": "hi {{ trigger.absent }}"}})

    assert raised.value.code == "template_undefined"
    assert raised.value.path == "/params/msg"
    assert "trigger.absent" in raised.value.message


async def test_unclosed_placeholder_is_template_syntax(expressions: Expressions) -> None:
    with pytest.raises(TemplateError) as raised:
        await _resolve(expressions, {"v": "oops {{ trigger.n"})

    assert raised.value.code == "template_syntax"
    assert raised.value.path == "/v"


# ---- references to steps that did not run -------------------------------------------


async def test_reference_to_a_step_that_never_ran_is_null(expressions: Expressions) -> None:
    data = _data({}, ("skipped",))

    whole = await _resolve(expressions, {"v": "{{ steps.skipped.output }}"}, data)
    interpolated = await _resolve(expressions, {"v": "a{{ steps.skipped.output }}b"}, data)

    assert whole == {"v": None}
    assert interpolated == {"v": "ab"}


async def test_reference_to_an_unknown_step_key_is_undefined(expressions: Expressions) -> None:
    with pytest.raises(TemplateError) as raised:
        await _resolve(expressions, {"v": "{{ steps.nope.output }}x"}, _data({}, ("skipped",)))

    assert raised.value.code == "template_undefined"


# ---- expression fields and plain values -----------------------------------------------


async def test_expression_fields_are_left_for_the_node_to_evaluate(
    expressions: Expressions,
) -> None:
    config = {"expression": "{{ trigger.n }}", "other": "{{ trigger.n }}"}

    resolved = await _resolve(expressions, config, expression_fields=("/expression",))

    assert resolved == {"expression": "{{ trigger.n }}", "other": 5}


async def test_values_without_placeholders_pass_through_unchanged(
    expressions: Expressions,
) -> None:
    config = {"a": 1, "b": [True, None, "plain"], "c": {"d": 2.5}}

    assert await _resolve(expressions, config) == config


async def test_resolving_returns_a_copy_and_keeps_the_input(expressions: Expressions) -> None:
    config = {"v": "{{ trigger.n }}", "list": ["{{ trigger.n }}"]}

    resolved = await _resolve(expressions, config)

    assert resolved == {"v": 5, "list": [5]}
    assert config == {"v": "{{ trigger.n }}", "list": ["{{ trigger.n }}"]}
