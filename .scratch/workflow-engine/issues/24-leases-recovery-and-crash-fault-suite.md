# 24: Leases, recovery and the crash-fault suite

**What to build:** Crashed workers never lose or double-commit work. Heartbeats extend leases, the claim query recovers expired ones, and seam B proves it with real SIGKILLed subprocesses.

**Blocked by:** 23 (Retries and error classification), 19 (Edge states and trigger rules)

**Status:** ready-for-agent

- [ ] Leases are 30 s, extended every 10 s by a heartbeat task; per-Node execution timeouts default to 30 s (max 5 min)
- [ ] The claim query also takes `running` Steps whose lease has expired; an expired lease counts as an Attempt with `lease_expired`
- [ ] Named failpoints (`after_claim`, `after_executor_before_commit`, `mid_completion_tx`, `before_heartbeat`, …) are inert unless `FAILPOINTS` enables them
- [ ] Seam B runs worker subprocesses and SIGKILLs them at failpoints; each Step's result is still committed exactly once, and every Run finalizes
- [ ] The concurrency test (4 workers, 20 parallel branches merging into one Node, 200 times) shows the merge enqueued exactly once
- [ ] A late completion from a worker whose lease expired is fenced out
