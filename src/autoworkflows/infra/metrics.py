"""The engine's OpenTelemetry metrics (spec "Observability", ticket 56).

Engine code calls one typed helper per event, such as `metrics.step_claimed(lag_s)`. The
instruments are module state, built by `install`. Until `install` is called they are no-ops, so
the engine never needs a metrics provider to run.

Labels are fixed and low-cardinality, and none of them is a Workspace, Workflow or Run id:
  steps_claimed_total                  (no labels)
  step_queue_lag_seconds               (no labels)
  step_duration_seconds{node_type,outcome}   per Attempt, from its DB timing
  attempts_total{node_type,error_class}      per Attempt; error_class is "none" on success
  lease_expired_total                  (no labels)
  deferrals_total                      (no labels)
  runs_finished_total{status}
  queue_depth{status}                  observable gauge: queued, waiting, running
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from opentelemetry.metrics import (
    CallbackOptions,
    Counter,
    Histogram,
    Meter,
    MeterProvider,
    Observation,
    get_meter,
)

METER_NAME = "autoworkflows.engine"
QUEUE_STATUSES = ("queued", "waiting", "running")
NO_ERROR_CLASS = "none"

# The label keys each metric may carry. The metrics test asserts exactly these.
LABELS: Mapping[str, frozenset[str]] = {
    "steps_claimed_total": frozenset(),
    "step_queue_lag_seconds": frozenset(),
    "step_duration_seconds": frozenset({"node_type", "outcome"}),
    "attempts_total": frozenset({"node_type", "error_class"}),
    "lease_expired_total": frozenset(),
    "deferrals_total": frozenset(),
    "runs_finished_total": frozenset({"status"}),
    "queue_depth": frozenset({"status"}),
}


@dataclass
class _Instruments:
    steps_claimed: Counter
    queue_lag: Histogram
    step_duration: Histogram
    attempts: Counter
    lease_expired: Counter
    deferrals: Counter
    runs_finished: Counter


_instruments: _Instruments | None = None
# The last queue depth read by a worker, by status. The gauge's callback reports it.
_queue_depth: dict[str, int] = {status: 0 for status in QUEUE_STATUSES}


def install(provider: MeterProvider | None = None) -> None:
    """Build the instruments on `provider` (None: the global provider, a no-op until one is set).
    Calling it again replaces them, so a test can point the engine at its own reader."""
    global _instruments
    meter: Meter = get_meter(METER_NAME, meter_provider=provider)
    meter.create_observable_gauge(
        "queue_depth",
        callbacks=[_observe_queue_depth],
        description="Steps by status, as last read by a worker",
    )
    _instruments = _Instruments(
        steps_claimed=meter.create_counter(
            "steps_claimed_total", description="Steps claimed by a worker"
        ),
        queue_lag=meter.create_histogram(
            "step_queue_lag_seconds",
            description="Seconds from a Step becoming due to its claim",
        ),
        step_duration=meter.create_histogram(
            "step_duration_seconds",
            description="Seconds an Attempt ran, by Node type and Attempt outcome",
        ),
        attempts=meter.create_counter(
            "attempts_total", description="Attempts ended, by Node type and error class"
        ),
        lease_expired=meter.create_counter(
            "lease_expired_total", description="Attempts whose lease lapsed"
        ),
        deferrals=meter.create_counter(
            "deferrals_total", description="Steps deferred by an empty outbound bucket"
        ),
        runs_finished=meter.create_counter(
            "runs_finished_total", description="Runs finished, by final status"
        ),
    )


def _observe_queue_depth(_options: CallbackOptions) -> Iterable[Observation]:
    return [Observation(count, {"status": status}) for status, count in _queue_depth.items()]


def set_queue_depth(counts: Mapping[str, int]) -> None:
    """Record the Steps per status read by a worker. Statuses it does not name read as zero."""
    for status in QUEUE_STATUSES:
        _queue_depth[status] = int(counts.get(status, 0))


def step_claimed(queue_lag_s: float) -> None:
    if _instruments is None:
        return
    _instruments.steps_claimed.add(1)
    _instruments.queue_lag.record(max(queue_lag_s, 0.0))


def attempt_finished(
    *, node_type: str, outcome: str, error_class: str | None, duration_s: float
) -> None:
    if _instruments is None:
        return
    _instruments.attempts.add(
        1, {"node_type": node_type, "error_class": error_class or NO_ERROR_CLASS}
    )
    _instruments.step_duration.record(
        max(duration_s, 0.0), {"node_type": node_type, "outcome": outcome}
    )


def lease_expired() -> None:
    if _instruments is not None:
        _instruments.lease_expired.add(1)


def deferred() -> None:
    if _instruments is not None:
        _instruments.deferrals.add(1)


def run_finished(status: str) -> None:
    if _instruments is not None:
        _instruments.runs_finished.add(1, {"status": status})
