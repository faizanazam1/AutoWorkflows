"""OpenTelemetry tracing for Runs (ticket 18 spike; findings in docs/agents/tracing-spike.md).

The model (spec "Observability"):
- trace id = Run id (the Run's UUID as a 128-bit integer). Every Attempt span carries it.
- the Root Run span has a span id derived from the Run id. It is emitted once, when the Run
  finishes, with explicit start (created_at) and end (finished_at) times.
- each Attempt is one span, emitted after its completion transaction commits. Its parent is the
  root span id, reached through a remote parent SpanContext built from the Run id.

How the ids are forced:
- Attempt spans get their trace id from the parent SpanContext, which we build from the Run id.
  The IdGenerator is not involved in that path.
- The root span has no parent, so the SDK asks the IdGenerator for both its trace id and span
  id. RunIdGenerator returns the forced pair from a contextvar, which is set only for the one
  synchronous start_span call that creates the root span.

Nothing here touches the database. The engine reads the timing it needs after its transaction
commits and passes plain records in (engine/trace_export.py).
"""

import hashlib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.sdk.trace import SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.id_generator import RandomIdGenerator
from opentelemetry.trace import (
    NonRecordingSpan,
    Span,
    SpanContext,
    Status,
    StatusCode,
    TraceFlags,
    Tracer,
)

TRACER_NAME = "autoworkflows.engine"
ROOT_SPAN_NAME = "run"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_NANOS_PER_MICRO = 1000


@dataclass(frozen=True)
class _ForcedIds:
    trace_id: int | None
    span_id: int | None


_FORCED: ContextVar[_ForcedIds | None] = ContextVar("aw_forced_trace_ids", default=None)


class RunIdGenerator(RandomIdGenerator):
    """An IdGenerator that returns forced ids while a `forced_ids` block is active, and random
    ids otherwise. Only the root span is created inside such a block."""

    def generate_trace_id(self) -> int:
        forced = _FORCED.get()
        if forced is not None and forced.trace_id is not None:
            return forced.trace_id
        return super().generate_trace_id()

    def generate_span_id(self) -> int:
        forced = _FORCED.get()
        if forced is not None and forced.span_id is not None:
            return forced.span_id
        return super().generate_span_id()

    def is_trace_id_random(self) -> bool:
        # A forced trace id is the Run id, not random bits, so the W3C random-trace-id flag stays
        # off for it.
        forced = _FORCED.get()
        if forced is not None and forced.trace_id is not None:
            return False
        return super().is_trace_id_random()


@contextmanager
def _forced_ids(trace_id: int | None, span_id: int | None) -> Iterator[None]:
    token = _FORCED.set(_ForcedIds(trace_id=trace_id, span_id=span_id))
    try:
        yield
    finally:
        _FORCED.reset(token)


def new_tracer_provider(*processors: SpanProcessor) -> TracerProvider:
    """A provider that uses RunIdGenerator. Anything that injects a provider into the engine must
    build it here, or the root span's ids are random."""
    provider = TracerProvider(id_generator=RunIdGenerator())
    for processor in processors:
        provider.add_span_processor(processor)
    return provider


def trace_id_for_run(run_id: uuid.UUID) -> int:
    """The trace id of a Run: its UUID as a 128-bit integer."""
    return run_id.int


def root_span_id_for_run(run_id: uuid.UUID) -> int:
    """The root span id of a Run: the first 8 bytes of sha256(run id), big-endian, never zero
    (an all-zero span id is invalid in OTel)."""
    digest = hashlib.sha256(run_id.bytes).digest()
    return int.from_bytes(digest[:8], "big") or 1


def to_unix_nanos(moment: datetime) -> int:
    """A timezone-aware datetime as Unix nanoseconds, exact to the microsecond."""
    return (moment - _EPOCH) // timedelta(microseconds=1) * _NANOS_PER_MICRO


@dataclass(frozen=True)
class AttemptRecord:
    """One finished Attempt, with the timing the database recorded for it."""

    run_id: uuid.UUID
    step_id: uuid.UUID
    node_key: str
    node_type: str
    attempt: int
    started_at: datetime
    finished_at: datetime
    outcome: str
    error_class: str | None


@dataclass(frozen=True)
class RunRecord:
    """A finished Run, with the timing the database recorded for it."""

    run_id: uuid.UUID
    status: str
    failure_reason: str | None
    created_at: datetime
    finished_at: datetime


class RunTracing:
    """Emits the spans of Runs through a provider built by `new_tracer_provider`."""

    def __init__(self, provider: TracerProvider) -> None:
        self._tracer: Tracer = provider.get_tracer(TRACER_NAME)

    def attempt(self, record: AttemptRecord) -> None:
        """Emit one Attempt span, parented to the Run's derived root span id."""
        parent = NonRecordingSpan(
            SpanContext(
                trace_id=trace_id_for_run(record.run_id),
                span_id=root_span_id_for_run(record.run_id),
                is_remote=True,
                # ParentBased samplers drop children of an unsampled remote parent, so the
                # synthetic parent must say it is sampled.
                trace_flags=TraceFlags(TraceFlags.SAMPLED),
            )
        )
        span = self._tracer.start_span(
            f"step {record.node_key}",
            context=trace.set_span_in_context(parent),
            start_time=to_unix_nanos(record.started_at),
            attributes={
                "run_id": str(record.run_id),
                "step_id": str(record.step_id),
                "node_key": record.node_key,
                "node_type": record.node_type,
                "attempt": record.attempt,
                "outcome": record.outcome,
            },
        )
        if record.error_class is not None:
            span.set_attribute("error_class", record.error_class)
        if record.outcome == "failed":
            span.set_status(Status(StatusCode.ERROR, record.error_class))
        span.end(end_time=to_unix_nanos(record.finished_at))

    def root(self, record: RunRecord) -> None:
        """Emit the Root Run span with the derived span id. Call once, at finalize."""
        with _forced_ids(
            trace_id=trace_id_for_run(record.run_id),
            span_id=root_span_id_for_run(record.run_id),
        ):
            span: Span = self._tracer.start_span(
                ROOT_SPAN_NAME,
                # An empty context, so no ambient span becomes the parent.
                context=Context(),
                start_time=to_unix_nanos(record.created_at),
                attributes=_root_attributes(record),
            )
        if record.status == "failed":
            span.set_status(Status(StatusCode.ERROR, record.failure_reason))
        span.end(end_time=to_unix_nanos(record.finished_at))


def _root_attributes(record: RunRecord) -> dict[str, str]:
    attributes = {"run_id": str(record.run_id), "status": record.status}
    if record.failure_reason is not None:
        attributes["failure_reason"] = record.failure_reason
    return attributes
