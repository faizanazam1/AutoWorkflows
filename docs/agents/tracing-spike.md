# Tracing spike (ticket 18): findings

Proves the tracing model from spec "Observability" with an in-memory exporter. Ticket 56 builds on
it (OTLP config, production wiring, metrics and logs). The approach works, so no ADR was needed.

## What was built

- `src/autoworkflows/infra/tracing.py`: the OTel side. No database, no engine or api imports.
  - `RunIdGenerator`: an SDK `IdGenerator` that returns forced ids from a contextvar, and random
    ids otherwise.
  - `new_tracer_provider(*processors)`: builds a provider with that generator. Any provider
    injected into the engine must come from here.
  - `root_span_id_for_run(run_id)`: the first 8 bytes of sha256(run id), big-endian, never zero.
  - `RunTracing.attempt(record)` and `RunTracing.root(record)` emit the spans.
- `src/autoworkflows/engine/trace_export.py`: reads the committed timing from the database and
  calls `RunTracing`. Failures are logged and dropped, so tracing cannot fail a completed Step.
- Hooks (small, after commit):
  - `engine/runtime.py` `run_claimed_step`: a `tracing` argument (default None). After the
    completion transaction commits, it exports the Attempt span if the completion was not fenced,
    and the root span if the completion finalized the Run.
  - `engine/transitions.py` `complete_step`: returns `"finalized"` when the same transaction
    finalized the Run. The result type is now `Literal["completed", "finalized", "fenced"]`.
  - `engine/worker.py` `Worker(..., tracer_provider=None)` and `tests/harness/engine.py`
    `EngineHarness(..., tracer_provider=None)`: both default to no spans.
- `tests/engine/test_tracing.py`: a 3-Step chain (one trace, root plus three Attempt spans), and
  a failing variant (root and failed Attempt marked as errors, the downstream Step has no span).
- Dependencies: `opentelemetry-api`, `opentelemetry-sdk` (`uv add`).

## The model, as built

- **Trace id = Run id.** Attempt spans get their trace id from a remote parent `SpanContext`
  built from the Run's UUID (`run_id.int`). The IdGenerator is not on that path. For the root
  span (no parent), the SDK asks the generator for the trace id, and the generator returns the
  Run id from a contextvar that is set only around that one `start_span` call. So the generator
  makes the root's trace id equal the Run id, and the parent context does the same for the
  Attempts. The ticket checkbox is met in that sense.
- **Root span id** is `root_span_id_for_run(run_id)`, forced the same way. Attempt spans have
  that id as parent. The root has no parent.
- **Timing comes from the database**: `step_attempts.started_at/finished_at` for an Attempt,
  `runs.created_at/finished_at` for the root. Both are read after the transaction commits.
- **Emission happens once.** Only the completion transaction that brings `pending_steps` to 0
  returns `"finalized"`, so only it emits the root. The attempt exporter skips fenced completions.

## Gotchas found

- The synthetic remote parent must have `TraceFlags.SAMPLED`. The default `ParentBased` sampler
  drops children of an unsampled remote parent, and the spans silently disappear.
- The SDK asks the generator for the trace id only when there is no valid parent. Forcing
  the root's trace id therefore only works through the contextvar for the root.
- A forced trace id is not random bits, so `is_trace_id_random()` returns False for it.
- The test harness database runs on a fake clock that does not move on its own (ADR-0008).
  Every timestamp in a test run is identical, so the timing assertions are non-strict. The test
  proves the explicit start and end times are passed through, not that distinct instants order.

## Limits (for ticket 56 and later)

- **Orphan spans until finalize.** An in-flight Run has Attempt spans whose parent (the root)
  does not exist yet. Backends that show a trace only when its root has arrived will show a
  partial trace, and a long Run has no root in the UI until it finishes.
- **Multi-day Runs.** A Run may last up to the 7-day timeout. The root span is exported at the
  end, so its start can be days before its export. Backends with ingest or retention windows
  shorter than that can drop the trace or show it as incomplete. Nothing in the engine can fix
  this; it has to be accepted or the Run timeout reduced.
- **Attempts that never complete emit nothing.** A worker crash, a lease expiry (ticket 24) and a
  fenced completion all end an Attempt with no span. Ticket 24 should emit an Attempt span with
  `outcome=lease_expired`, or those Attempts are lost from the trace.
- **An executor that raises out of `run_claimed_step`** (not a `Fail`) completes nothing, so it
  emits nothing. Only completed Steps are exported.
- **Export is after commit, so a crash in between loses the span.** Production would use a
  batching processor, which can also lose spans on a crash. Acceptable for telemetry; a Run's
  state is never affected.
- **Child Runs are not joined.** Loop and Sub-workflow Child Runs should hang under the parent
  Step's span (spec). That needs the child's root parent to be the Step's span id, not the
  derived root id. Not in this spike.
- **Production has no provider.** `main.py` passes no `tracer_provider`, so spans are off. Ticket
  56 adds the provider with OTLP from `OTEL_*` variables.
- **Concurrency of finalize is argued, not tested.** Exactly one transaction sees `pending_steps`
  reach 0, so exactly one root is emitted. The test runs one worker at a time.
