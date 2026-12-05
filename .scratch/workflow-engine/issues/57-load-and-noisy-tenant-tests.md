# 57: Load and noisy-tenant tests

**What to build:** The engine's limits are measured and stated, not guessed.

**Blocked by:** 41 (Fair scheduling), 34 (Webhook Trigger and intake idempotency)

**Status:** ready-for-agent

- [ ] A load test measures queue throughput in Steps per second
- [ ] A load test measures webhook intake rate
- [ ] A noisy-tenant test shows bounded queue lag for a quiet Workspace while another floods
- [ ] The results are recorded in the design doc's measured-limits section; load tests don't run on every PR
