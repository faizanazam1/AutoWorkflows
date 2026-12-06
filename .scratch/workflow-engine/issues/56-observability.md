# 56: Observability

**What to build:** The operator sees the engine's health. Interviewers see a full local observability stack.

**Blocked by:** 18 (Tracing spike)

**Status:** resolved

- [x] The spec's metrics are exported through OTLP with no Workspace or Workflow labels
- [x] Structured JSON logs carry `run_id`, `step_id`, `attempt` and `trace_id`
- [x] Exporters are configured only through `OTEL_*` env vars: Grafana Cloud in production, off when unset
- [x] The compose `observability` profile runs the collector, Prometheus, Grafana and Jaeger, with a provisioned dashboard

## Comments

- Lead: metrics in `infra/metrics.py`, exporters built only from `OTEL_*` env vars (`infra/telemetry.py`), JSON logs with `run_id`, `step_id`, `attempt`, `trace_id` (`infra/logging_setup.py`). Production now passes a tracer provider to the worker; before this no spans were exported.
- `step_duration_seconds` is per Attempt. Runs that time out or are cancelled emit `runs_finished_total` but still no Root Run span.
- The compose `observability` profile passes `docker compose config` but has not been started here (images not pulled).
- Lead (code review): Child Runs start their own trace; they do not yet join the root trace under the Loop or Sub-workflow Step's span.
