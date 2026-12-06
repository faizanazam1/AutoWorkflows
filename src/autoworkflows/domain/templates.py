"""Template parsing and the expression-analysis protocol (spec: "Expressions and Templates").

A Template is a config string containing `{{ expr }}` placeholders. This module splits such a
string into literal text and placeholders. It does not evaluate anything: evaluation lives in
infra. Reference extraction needs the JSONata parse tree, which the domain cannot import, so
the domain only declares the protocol (ExpressionAnalyzer) that infra implements.
"""

from dataclasses import dataclass
from typing import Protocol, cast

OPEN = "{{"
CLOSE = "}}"


class TemplateSyntaxError(Exception):
    """An unclosed or empty `{{ }}` placeholder."""


class ExpressionSyntaxError(Exception):
    """An expression that does not parse, or uses a feature RE2 cannot provide.

    `code` is the problem code to report: `expression_syntax`, or `unsupported_feature` for a
    feature the shared expression language does not allow.
    """

    def __init__(self, message: str, code: str = "expression_syntax") -> None:
        super().__init__(message)
        self.code = code


class ExpressionAnalyzer(Protocol):
    def references(self, expr: str) -> set[tuple[str, ...]]:
        """Root path segments the expression reads from its input, e.g. ("steps", "fetch",
        "output") for `steps.fetch.output.items`, and ("trigger", "id") for `trigger.id`.

        Variables and function calls are not references. Raises ExpressionSyntaxError when the
        expression does not parse."""
        ...


@dataclass(frozen=True)
class Text:
    text: str


@dataclass(frozen=True)
class Placeholder:
    expression: str


Segment = Text | Placeholder


@dataclass(frozen=True)
class Template:
    segments: tuple[Segment, ...]

    @property
    def placeholders(self) -> tuple[Placeholder, ...]:
        return tuple(seg for seg in self.segments if isinstance(seg, Placeholder))

    @property
    def is_whole(self) -> bool:
        """True when the value is exactly one placeholder, ignoring surrounding whitespace.

        A whole-field Template keeps the JSON type of its expression's result."""
        if len(self.placeholders) != 1:
            return False
        return all(seg.text.strip() == "" for seg in self.segments if isinstance(seg, Text))


def parse_template(value: str) -> Template:
    """Split a string into literal text and placeholders.

    A placeholder ends at the first `}}` that is outside a string literal and outside any
    brackets inside the expression, so `{{ {"a": {"b": 1}} }}` parses as one placeholder.
    """
    segments: list[Segment] = []
    cursor = 0
    while True:
        start = value.find(OPEN, cursor)
        if start == -1:
            break
        if start > cursor:
            segments.append(Text(value[cursor:start]))
        end = _find_close(value, start + len(OPEN))
        if end == -1:
            raise TemplateSyntaxError(f"Unclosed '{OPEN}' at offset {start}")
        expression = value[start + len(OPEN) : end].strip()
        if not expression:
            raise TemplateSyntaxError(f"Empty '{OPEN} {CLOSE}' placeholder at offset {start}")
        segments.append(Placeholder(expression))
        cursor = end + len(CLOSE)
    if cursor < len(value):
        segments.append(Text(value[cursor:]))
    return Template(tuple(segments))


def _find_close(value: str, pos: int) -> int:
    """Index of the `}}` that closes a placeholder starting at pos, or -1."""
    depth = 0
    quote: str | None = None
    i = pos
    while i < len(value):
        char = value[i]
        if quote is not None:
            if char == "\\":
                i += 2
                continue
            if char == quote:
                quote = None
        elif char in "\"'`":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            if char == "}" and depth == 0 and value.startswith(CLOSE, i):
                return i
            depth = max(0, depth - 1)
        i += 1
    return -1


def escape_pointer_part(part: object) -> str:
    return str(part).replace("~", "~0").replace("/", "~1")


def find_templates(config: object, path: str = "") -> list[tuple[str, str]]:
    """Every string value in a config tree that contains `{{`, as (JSON pointer, value).

    The pointer is relative to the config object: "" for the root, "/params/msg" otherwise."""
    found: list[tuple[str, str]] = []
    if isinstance(config, dict):
        for key, child in cast("dict[str, object]", config).items():
            found.extend(find_templates(child, f"{path}/{escape_pointer_part(key)}"))
    elif isinstance(config, list):
        for index, child in enumerate(cast("list[object]", config)):
            found.extend(find_templates(child, f"{path}/{index}"))
    elif isinstance(config, str) and OPEN in config:
        found.append((path, config))
    return found
