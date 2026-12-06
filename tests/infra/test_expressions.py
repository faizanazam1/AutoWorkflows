"""JSONata evaluation through the Expressions interface. No database."""

import asyncio
import threading
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest

from autoworkflows.infra import expressions as expressions_module
from autoworkflows.infra.expressions import UNDEFINED, ExpressionError, Expressions


@pytest.fixture
def expressions() -> Iterator[Expressions]:
    pool = Expressions()
    yield pool
    pool.close()


async def _evaluate_error(pool: Expressions, expr: str, data: Any = None) -> ExpressionError:
    try:
        await pool.evaluate(expr, data if data is not None else {})
    except ExpressionError as exc:
        return exc
    raise AssertionError(f"expected {expr!r} to fail")


async def test_basic_evaluation_returns_the_json_value(expressions: Expressions) -> None:
    assert await expressions.evaluate("1 + 2", {}) == 3
    assert await expressions.evaluate("steps.a.output", {"steps": {"a": {"output": [1, "x"]}}}) == [
        1,
        "x",
    ]


async def test_json_null_is_none_and_undefined_is_the_sentinel(expressions: Expressions) -> None:
    data = {"x": None}

    assert await expressions.evaluate("x", data) is None
    assert await expressions.evaluate("missing", data) is UNDEFINED
    assert UNDEFINED is not None


async def test_coalescing_and_default_operators(expressions: Expressions) -> None:
    data = {"x": None}

    # ?? defaults only undefined values, so an explicit null stays null.
    assert await expressions.evaluate('x ?? "d"', data) is None
    assert await expressions.evaluate('missing ?? "d"', data) == "d"
    # ?: defaults null and empty values too.
    assert await expressions.evaluate('x ?: "d"', data) == "d"


async def test_concatenating_null_gives_the_literal_null_text(expressions: Expressions) -> None:
    assert await expressions.evaluate('"a" & null', {}) == "anull"


async def test_undefined_inside_an_array_is_dropped(expressions: Expressions) -> None:
    assert await expressions.evaluate("[1, missing]", {}) == [1]


async def test_syntax_errors_are_expression_syntax(expressions: Expressions) -> None:
    with pytest.raises(ExpressionError) as parsed:
        expressions.parse("1 +")
    assert parsed.value.code == "expression_syntax"

    error = await _evaluate_error(expressions, "1 +")
    assert error.code == "expression_syntax"


async def test_guillemet_template_strings_are_unsupported(expressions: Expressions) -> None:
    with pytest.raises(ExpressionError) as parsed:
        expressions.parse("«a»")
    assert parsed.value.code == "unsupported_feature"

    error = await _evaluate_error(expressions, "«a»")
    assert error.code == "unsupported_feature"


async def test_non_tail_recursion_hits_the_stack_limit(expressions: Expressions) -> None:
    error = await _evaluate_error(
        expressions, "($f := function($n){ $n = 0 ? 0 : 1 + $f($n - 1) }; $f(100000))"
    )

    assert error.code == "expression_too_deep"


async def test_huge_sequence_hits_the_sequence_limit(expressions: Expressions) -> None:
    error = await _evaluate_error(expressions, "[1..100000]")

    assert error.code == "expression_sequence_limit"


async def test_sequences_under_the_limit_are_fine(expressions: Expressions) -> None:
    assert await expressions.evaluate("$count([1..9000])", {}) == 9000


async def test_endless_loop_times_out_within_a_second(expressions: Expressions) -> None:
    started = time.perf_counter()

    error = await _evaluate_error(expressions, "($f := function($n){ $f($n + 1) }; $f(0))")

    assert error.code == "expression_timeout"
    assert time.perf_counter() - started < 1.0


async def test_evaluation_runs_on_a_worker_thread_not_the_loop(
    expressions: Expressions, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []
    original = expressions_module._evaluate_in_thread  # pyright: ignore[reportPrivateUsage]

    def recording(expr: str, data: Any) -> Any:
        seen.append(threading.current_thread().name)
        return original(expr, data)

    monkeypatch.setattr(expressions_module, "_evaluate_in_thread", recording)

    await expressions.evaluate("1", {})

    assert seen and seen[0] != threading.current_thread().name
    assert seen[0].startswith("jsonata")


async def test_the_loop_keeps_running_during_a_slow_expression(expressions: Expressions) -> None:
    """A 200 ms busy expression must not stop the event loop from scheduling other work."""
    busy = asyncio.ensure_future(
        expressions.evaluate("($f := function($n){ $f($n + 1) }; $f(0))", {})
    )
    ticks = 0
    while not busy.done():
        ticks += 1
        await asyncio.sleep(0)

    assert ticks > 0
    with pytest.raises(ExpressionError):
        await busy


async def test_backreference_is_rejected_because_re2_cannot_compile_it(
    expressions: Expressions,
) -> None:
    with pytest.raises(ExpressionError) as parsed:
        expressions.parse(r'$match("aa", /(a)\1/)')
    assert parsed.value.code == "unsupported_feature"


async def test_regex_literals_run_on_re2(expressions: Expressions) -> None:
    assert await expressions.evaluate('$match("ABC", /b/i).match', {}) == "B"
    assert await expressions.evaluate('$replace("a1b22", /[0-9]+/, "#")', {}) == "a#b#"
    assert await expressions.evaluate('$match("ééx", /x/).index', {}) == 2


@pytest.fixture
async def closed_pool() -> AsyncIterator[Expressions]:
    pool = Expressions()
    pool.close()
    yield pool


async def test_closed_pool_refuses_new_work(closed_pool: Expressions) -> None:
    with pytest.raises(RuntimeError):
        await closed_pool.evaluate("1", {})
