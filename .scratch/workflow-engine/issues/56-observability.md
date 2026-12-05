# 56: Observability

**What to build:** The operator sees the engine's health. Interviewers see a full local observability stack.

**Blocked by:** 18 (Tracing spike)

**Status:** ready-for-agent

- [ ] The spec's metrics are exported through OTLP with no Workspace or Workflow labels
- [ ] Structured JSON logs carry `run_id`, `step_id`, `attempt` and `trace_id`
- [ ] Exporters are configured only through `OTEL_*` env vars: Grafana Cloud in production, off when unset
- [ ] The compose `observability` profile runs the collector, Prometheus, Grafana and Jaeger, with a provisioned dashboard
