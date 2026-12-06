"""The shared expression corpus through the Expressions interface (spec "Testing Decisions").

The same file, tests/corpus/expressions.json, runs through the reference jsonata-js library in
frontend/src/expressions/corpus.test.ts. A case that the two libraries disagree on fails on one
side or the other, so CI catches the divergence.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from autoworkflows.infra.expressions import UNDEFINED, ExpressionError, Expressions

CORPUS_PATH = Path(__file__).resolve().parents[1] / "corpus" / "expressions.json"
CASES: list[dict[str, Any]] = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))

CATEGORY_BY_CODE: dict[str, str] = {
    "expression_syntax": "syntax",
    "expression_error": "type",
    "expression_too_deep": "too_deep",
    "expression_timeout": "timeout",
    "expression_sequence_limit": "sequence_limit",
    "unsupported_feature": "unsupported",
}


def _canonical(value: Any) -> Any:
    """Makes JSON numbers comparable: integral floats become ints, and bools stay bools."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    return value


def _dump(value: Any) -> str:
    return json.dumps(_canonical(value), sort_keys=True)


def _expected(expect: dict[str, Any]) -> tuple[str, Any]:
    if "error" in expect:
        return ("error", expect["error"])
    if expect.get("undefined") is True:
        return ("undefined", None)
    return ("value", _dump(expect["value"]))


async def _outcome(pool: Expressions, case: dict[str, Any]) -> tuple[str, Any]:
    try:
        value = await pool.evaluate(case["expression"], case["input"])
    except ExpressionError as exc:
        return ("error", CATEGORY_BY_CODE[exc.code])
    if value is UNDEFINED:
        return ("undefined", None)
    return ("value", _dump(value))


@pytest.fixture(scope="module")
def pool() -> Iterator[Expressions]:
    expressions = Expressions()
    yield expressions
    expressions.close()


@pytest.mark.parametrize("case", CASES, ids=[case["name"] for case in CASES])
async def test_corpus_case(case: dict[str, Any], pool: Expressions) -> None:
    assert await _outcome(pool, case) == _expected(case["expect"])


def test_corpus_names_are_unique() -> None:
    names = [case["name"] for case in CASES]

    assert len(set(names)) == len(names)


def test_no_corpus_expression_uses_guillemet_template_strings() -> None:
    offenders = [
        case["name"] for case in CASES if "«" in case["expression"] or "»" in case["expression"]
    ]

    assert offenders == []


KNOWN_PATH = CORPUS_PATH.with_name("known_divergences.json")
KNOWN: list[dict[str, Any]] = json.loads(KNOWN_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", KNOWN, ids=[case["name"] for case in KNOWN])
async def test_known_divergence_python_side(case: dict[str, Any], pool: Expressions) -> None:
    """Documented library divergences (ADR-0007): each side's behaviour is pinned, so a change
    in either library shows up here instead of silently."""
    assert case["python"] != case["js"]
    assert await _outcome(pool, case) == _expected(case["python"])


def test_no_divergence_names_leak_into_the_corpus() -> None:
    assert not [case["name"] for case in CASES if case["name"].startswith("known_divergence")]
