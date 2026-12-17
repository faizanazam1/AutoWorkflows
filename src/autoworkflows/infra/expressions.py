"""The one interface for JSONata evaluation (spec: "Expressions and Templates", ADR-0007).

Every expression in the system, Templates and Transform expressions alike, goes through
`Expressions`. The library behind it is jsonata-python, so swapping it later means changing
this module only.

What is bounded, and how (ADR-0007 values):

- Stack depth 200. jsonata-python's Timebox raises D1011 when function-call nesting exceeds
  it. Tail calls inside conditionals are not counted, so an endless tail-recursive loop is
  stopped by the timeout instead.
- Timeout 200 ms. Timebox raises D1012. It is checked on entry and exit of each expression
  node, so a single long-running native call (one huge string operation, say) is not
  interrupted. Timebox starts its clock when a Jsonata object is constructed, so a fresh
  object is built inside the worker thread for each evaluation.
- Sequence length 10,000. Sequences built during evaluation raise D2015 past the limit.
  Range expressions above 10^7 are refused by the library (D2014) and mapped to the same code.
- Regex is RE2 (google-re2). The library takes a pluggable regex engine, so RE2 is plugged in
  directly. A pattern RE2 cannot compile (backreferences, lookaround) fails at parse time as
  `unsupported_feature`, because the library compiles regex literals while parsing.
- Threads. Evaluation runs in a bounded ThreadPoolExecutor, never on the event loop.
  `evaluate` waits at most WORKER_BACKSTOP_S, counting time queued for a worker. If the
  expression has not started by then it is cancelled. If it has started, the thread finishes
  on its own within the Timebox limits. A thread stuck in one native call cannot be killed,
  so it holds its worker until that call returns.

Not bounded: the size of values a single native function returns, and the size of the input
data. The library's sequence limit covers only sequences built during evaluation.

Not supported: `«…»` template strings. They parse silently to undefined in jsonata-python, so
they are rejected up front as `unsupported_feature`, as ADR-0007 requires.
"""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Final, Literal

import re2
from jsonata import Jsonata, Utils
from jsonata.jexception import JException
from jsonata.regex_engine import RegexFlags

ExpressionErrorCode = Literal[
    "expression_syntax",
    "expression_error",
    "expression_timeout",
    "expression_too_deep",
    "expression_sequence_limit",
    "unsupported_feature",
]

STACK_DEPTH = 200
TIMEOUT_MS = 200
SEQUENCE_LIMIT = 10_000
WORKER_BACKSTOP_S = 1.0
UNSUPPORTED_CHARACTERS = ("«", "»")

_RUNTIME_CODES: dict[str, ExpressionErrorCode] = {
    "D1011": "expression_too_deep",
    "D1012": "expression_timeout",
    "D2015": "expression_sequence_limit",
    "D2014": "expression_sequence_limit",
}
_NULL_TYPE: Final = type(Utils.NULL_VALUE)


class ExpressionError(Exception):
    def __init__(self, code: ExpressionErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: ExpressionErrorCode = code
        self.message = message


class _Undefined:
    """JSONata undefined: a missing path or an absent result. Distinct from JSON null."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "UNDEFINED"


UNDEFINED: Final[Any] = _Undefined()


@dataclass(frozen=True)
class ParsedExpression:
    source: str
    # The jsonata-python parse tree. Used by reference analysis; evaluation re-parses.
    ast: Any = field(repr=False)


def _re2_engine(pattern: str, flags: RegexFlags) -> Any:
    prefix = ("(?i)" if flags.case_insensitive else "") + ("(?m)" if flags.multiline else "")
    return re2.compile(prefix + pattern)


def _build(expr: str, *, bounded: bool) -> Jsonata:
    """Parse an expression. A bounded build also sets the runtime guardrails, and its Timebox
    clock starts now, so it must be built right before evaluating."""
    for character in UNSUPPORTED_CHARACTERS:
        if character in expr:
            raise ExpressionError(
                "unsupported_feature",
                f"The character {character!r} is not supported in expressions",
            )
    try:
        if bounded:
            return Jsonata(
                expr,
                regex_engine=_re2_engine,
                timeout=TIMEOUT_MS,
                stack=STACK_DEPTH,
                sequence=SEQUENCE_LIMIT,
            )
        return Jsonata(expr, regex_engine=_re2_engine)
    except JException as exc:
        raise _classify(exc) from exc
    except re2.error as exc:
        raise ExpressionError(
            "unsupported_feature", f"The regular expression is not supported by RE2: {exc}"
        ) from exc
    except RecursionError as exc:
        raise ExpressionError("expression_too_deep", "The expression is nested too deeply") from exc


def _classify(exc: JException) -> ExpressionError:
    code = str(exc.error)
    if code in _RUNTIME_CODES:
        return ExpressionError(_RUNTIME_CODES[code], str(exc))
    if code.startswith("S"):
        return ExpressionError("expression_syntax", str(exc))
    return ExpressionError("expression_error", str(exc))


def _to_library_input(value: Any) -> Any:
    """JSON null must reach jsonata-python as its NullValue. A Python None means undefined."""
    if value is None:
        return Utils.NULL_VALUE
    if isinstance(value, dict):
        return {key: _to_library_input(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_library_input(item) for item in value]
    return value


def _to_json(value: Any) -> Any:
    if isinstance(value, _NULL_TYPE):
        return None
    if isinstance(value, dict):
        return {str(key): _to_json(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_to_json(item) for item in value]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    raise ExpressionError(
        "expression_error",
        f"The expression produced a {type(value).__name__}, which is not a JSON value",
    )


class Expressions:
    """Parses and evaluates JSONata expressions. Create one per application."""

    def __init__(self, max_workers: int | None = None) -> None:
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="jsonata")

    def parse(self, expr: str) -> ParsedExpression:
        """Check syntax and parse. Cheap and synchronous, so validation can call it on save.

        Raises ExpressionError: `expression_syntax`, or `unsupported_feature` for `«»` or a
        regex RE2 cannot compile."""
        jsonata = _build(expr, bounded=False)
        return ParsedExpression(source=expr, ast=jsonata.ast)

    async def evaluate(self, expr: str, data: Any) -> Any:
        """Evaluate against `data` in the worker pool.

        Returns the JSON value, None for JSON null, or UNDEFINED when the expression yields
        nothing. Raises ExpressionError with one of the runtime codes."""
        loop = asyncio.get_running_loop()
        future = loop.run_in_executor(self._pool, _evaluate_in_thread, expr, data)
        try:
            return await asyncio.wait_for(future, timeout=WORKER_BACKSTOP_S)
        except TimeoutError as exc:
            raise ExpressionError(
                "expression_timeout",
                f"The expression did not finish within {WORKER_BACKSTOP_S} s",
            ) from exc

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)


def _evaluate_in_thread(expr: str, data: Any) -> Any:
    try:
        jsonata = _build(expr, bounded=True)
        jsonata.set_output_convert_nulls(False)
        raw = jsonata.evaluate(_to_library_input(data))
    except ExpressionError:
        raise
    except JException as exc:
        raise _classify(exc) from exc
    except RecursionError as exc:
        raise ExpressionError("expression_too_deep", "The expression recursed too deeply") from exc
    except Exception as exc:  # the library raises its own types for some bad inputs
        raise ExpressionError("expression_error", f"{type(exc).__name__}: {exc}") from exc
    if raw is None:
        return UNDEFINED
    return _to_json(raw)
