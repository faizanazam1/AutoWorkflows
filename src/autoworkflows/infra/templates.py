"""Resolve `{{ }}` Templates in a Node's config at run time (spec: "Expressions and Templates").

Rules:
- A field holding only `{{ expr }}` keeps the JSON type of the result. Undefined becomes null.
- Interpolation turns the result into text: null becomes "", objects and arrays become compact
  JSON, booleans and numbers use JSON spelling. Undefined is the fatal `template_undefined`,
  which names the field path.
- Fields listed in `expression_fields` hold a raw JSONata Expression. The Node evaluates them
  itself, so they are returned unchanged here.
- Fields listed in `literal_fields` are never Templates: they are returned unchanged, so a `{{ }}`
  in them stays literal (a credential id is one, so a Template cannot pick a credential).
- Each field is resolved once per call.

Errors raised here are TemplateError, always carrying the JSON pointer of the field.
"""

import json
from typing import Any

from autoworkflows.domain.templates import (
    Placeholder,
    TemplateSyntaxError,
    Text,
    escape_pointer_part,
    parse_template,
)
from autoworkflows.infra.expressions import UNDEFINED, ExpressionError, Expressions


class TemplateError(Exception):
    def __init__(self, code: str, path: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.path = path
        self.message = message


async def resolve_config(
    config: Any,
    data: dict[str, Any],
    expressions: Expressions,
    expression_fields: tuple[str, ...] = (),
    literal_fields: tuple[str, ...] = (),
) -> Any:
    """Return a resolved copy of config. `data` is the expression input built by
    domain.expression_data.build_expression_data."""
    return await _resolve(
        config, "", data, expressions, frozenset(expression_fields), frozenset(literal_fields)
    )


async def _resolve(
    value: Any,
    path: str,
    data: dict[str, Any],
    expressions: Expressions,
    expression_fields: frozenset[str],
    literal_fields: frozenset[str],
) -> Any:
    if path in literal_fields:
        return value
    if isinstance(value, dict):
        resolved: dict[str, Any] = {}
        for key, child in value.items():
            child_path = f"{path}/{escape_pointer_part(key)}"
            resolved[str(key)] = await _resolve(
                child, child_path, data, expressions, expression_fields, literal_fields
            )
        return resolved
    if isinstance(value, list):
        items: list[Any] = []
        for index, child in enumerate(value):
            items.append(
                await _resolve(
                    child, f"{path}/{index}", data, expressions, expression_fields, literal_fields
                )
            )
        return items
    if isinstance(value, str) and "{{" in value and path not in expression_fields:
        return await _resolve_string(value, path, data, expressions)
    return value


async def _resolve_string(
    value: str, path: str, data: dict[str, Any], expressions: Expressions
) -> Any:
    try:
        template = parse_template(value)
    except TemplateSyntaxError as exc:
        raise TemplateError("template_syntax", path, f"{path}: {exc}") from exc

    if template.is_whole:
        placeholder = template.placeholders[0]
        result = await _evaluate(placeholder, path, data, expressions)
        return None if result is UNDEFINED else result

    parts: list[str] = []
    for segment in template.segments:
        if isinstance(segment, Text):
            parts.append(segment.text)
            continue
        result = await _evaluate(segment, path, data, expressions)
        if result is UNDEFINED:
            raise TemplateError(
                "template_undefined",
                path,
                f"The expression {segment.expression!r} is undefined at {path}",
            )
        parts.append(_as_text(result))
    return "".join(parts)


async def _evaluate(
    placeholder: Placeholder, path: str, data: dict[str, Any], expressions: Expressions
) -> Any:
    try:
        return await expressions.evaluate(placeholder.expression, data)
    except ExpressionError as exc:
        raise TemplateError(exc.code, path, f"{path}: {exc.message}") from exc


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return json.dumps(value)
    return json.dumps(value, separators=(",", ":"))
