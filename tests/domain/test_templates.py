"""Pure tests for template parsing and expression data. No database, no app."""

import pytest

from autoworkflows.domain.expression_data import build_expression_data
from autoworkflows.domain.templates import (
    Placeholder,
    TemplateSyntaxError,
    Text,
    find_templates,
    parse_template,
)


def test_text_without_placeholders_is_one_text_segment() -> None:
    template = parse_template("just text")

    assert template.segments == (Text("just text"),)
    assert template.placeholders == ()
    assert not template.is_whole


def test_placeholders_are_split_from_literal_text() -> None:
    template = parse_template("hi {{ trigger.name }}, id={{steps.a.output.id}}!")

    assert template.segments == (
        Text("hi "),
        Placeholder("trigger.name"),
        Text(", id="),
        Placeholder("steps.a.output.id"),
        Text("!"),
    )
    assert not template.is_whole


def test_a_value_that_is_only_one_placeholder_is_whole() -> None:
    assert parse_template("{{ trigger.n }}").is_whole
    assert parse_template("   {{ trigger.n }}\n").is_whole


def test_two_placeholders_are_not_whole() -> None:
    assert not parse_template("{{ a }}{{ b }}").is_whole


def test_a_close_inside_a_string_literal_does_not_end_the_placeholder() -> None:
    template = parse_template('{{ "}}" & trigger.x }}')

    assert template.segments == (Placeholder('"}}" & trigger.x'),)


def test_nested_braces_do_not_end_the_placeholder_early() -> None:
    template = parse_template('{{ {"a": {"b": 1}} }} tail')

    assert template.segments == (Placeholder('{"a": {"b": 1}}'), Text(" tail"))


@pytest.mark.parametrize("value", ["{{ trigger.n", "x {{ a }} y {{ b"])
def test_unclosed_placeholder_is_a_syntax_error(value: str) -> None:
    with pytest.raises(TemplateSyntaxError):
        parse_template(value)


def test_empty_placeholder_is_a_syntax_error() -> None:
    with pytest.raises(TemplateSyntaxError):
        parse_template("{{   }}")


def test_stray_close_braces_outside_a_placeholder_are_text() -> None:
    assert parse_template("a }} b").segments == (Text("a }} b"),)


def test_find_templates_returns_json_pointers_to_strings_with_placeholders() -> None:
    config = {
        "plain": "no braces",
        "params": {"msg": "hi {{ trigger.n }}", "nested": [{"x": "{{ a }}"}, 3]},
        "a/b": {"~key": "{{ c }}"},
        "root_text": "{{ d }}",
    }

    found = sorted(find_templates(config))

    assert found == sorted(
        [
            ("/params/msg", "hi {{ trigger.n }}"),
            ("/params/nested/0/x", "{{ a }}"),
            ("/a~1b/~0key", "{{ c }}"),
            ("/root_text", "{{ d }}"),
        ]
    )


def test_find_templates_on_a_bare_string_uses_the_root_pointer() -> None:
    assert find_templates("{{ x }}") == [("", "{{ x }}")]


def test_expression_data_has_every_node_key_and_null_for_steps_that_did_not_run() -> None:
    data = build_expression_data({"id": 7}, {"a": [1]}, ["a", "b"])

    assert data == {
        "trigger": {"id": 7},
        "steps": {"a": {"output": [1]}, "b": {"output": None}},
    }


def test_expression_data_ignores_outputs_of_unknown_keys() -> None:
    data = build_expression_data(None, {"ghost": 1}, ["a"])

    assert data["steps"] == {"a": {"output": None}}
