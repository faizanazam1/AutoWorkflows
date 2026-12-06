# 57: Load and noisy-tenant tests

**What to build:** The engine's limits are measured and stated, not guessed.

**Blocked by:** 41 (Fair scheduling), 34 (Webhook Trigger and intake idempotency)

**Status:** resolved

- [x] A load test measures queue throughput in Steps per second
- [x] A load test measures webhook intake rate
- [x] A noisy-tenant test shows bounded queue lag for a quiet Workspace while another floods
- [x] The results are recorded in the design doc's measured-limits section; load tests don't run on every PR

## Comments

- Lead: load tests in `tests/load/`, marker `load`, deselected by default; run with `make load`. Numbers are in docs/design.md section 9 (4-CPU sandbox, not Railway).
- Observed, not fixed: a single webhook Trigger is bounded by its rate-limit bucket (burst 60, then 1/s), so the intake rate is measured over 100 Triggers. Never-claimed idle Workspaces sort first and are probed on every claim; the cost is about 0.3 ms per claim with 200 idle Workspaces.
