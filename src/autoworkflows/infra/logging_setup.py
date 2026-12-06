"""JSON logs on stdout, carrying the Run and Step a line belongs to (spec "Observability", Logs).

The worker binds the context of a claimed Step with `step_context(run_id, step_id)` and the
runtime adds the Attempt number with `set_attempt`. The context lives in a ContextVar, so
concurrent Steps in one process keep their own values.

The fields are attached by a LogRecord factory, not by a handler filter. So every record carries
them, including records that propagate to pytest's caplog handler, and a logger can not drop them
by bypassing a handler. A record outside a Step carries none of the four fields, and the JSON
line omits them.

trace_id is the Run id as the 32-hex-digit trace id tracing.py uses (trace id = Run id).
"""

import json
import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any
from uuid import UUID

CONTEXT_FIELDS = ("run_id", "step_id", "attempt", "trace_id")
_FACTORY_MARK = "_aw_log_context"
_JSON_MARK = "_aw_json_handler"

_EMPTY: Mapping[str, Any] = MappingProxyType({})
_context: ContextVar[Mapping[str, Any]] = ContextVar("aw_log_context", default=_EMPTY)


def trace_id_hex(run_id: UUID) -> str:
    """The trace id of a Run, as the 32-hex-digit string a trace backend shows."""
    return format(run_id.int, "032x")


@contextmanager
def step_context(run_id: UUID, step_id: UUID) -> Iterator[None]:
    """Bind run_id, step_id and trace_id for the log lines inside the block."""
    token = _context.set(
        {
            **_context.get(),
            "run_id": str(run_id),
            "step_id": str(step_id),
            "trace_id": trace_id_hex(run_id),
        }
    )
    try:
        yield
    finally:
        _context.reset(token)


def set_attempt(attempt: int) -> None:
    """Bind the Attempt number inside the current step_context. Has no effect outside one."""
    if "run_id" in _context.get():
        _context.set({**_context.get(), "attempt": attempt})


def install_log_context() -> None:
    """Make every LogRecord created from now on carry the bound context fields. Idempotent."""
    previous = logging.getLogRecordFactory()
    if getattr(previous, _FACTORY_MARK, False):
        return

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = previous(*args, **kwargs)
        for key, value in _context.get().items():
            setattr(record, key, value)
        return record

    setattr(factory, _FACTORY_MARK, True)
    logging.setLogRecordFactory(factory)


class JsonFormatter(logging.Formatter):
    """One JSON object per line: timestamp, level, logger, message, then the context fields the
    record carries, then exc_info when there is one."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in CONTEXT_FIELDS:
            if hasattr(record, field):
                payload[field] = getattr(record, field)
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str) -> None:
    """Send the root logger's output to stdout as JSON, at `level`. Handlers this function did not
    add (pytest's caplog, for one) are left alone. Calling it again replaces its own handler."""
    install_log_context()
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _JSON_MARK, False):
            root.removeHandler(handler)
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    setattr(handler, _JSON_MARK, True)
    root.addHandler(handler)
    root.setLevel(level.upper())
