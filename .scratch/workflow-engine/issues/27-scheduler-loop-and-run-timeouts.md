# 27: Scheduler loop and Run timeouts

**What to build:** Every worker process runs a scheduler loop (ADR-0004). Its first job is enforcing Run timeouts.

**Blocked by:** 26 (Cancellation)

**Status:** ready-for-agent

- [ ] The scheduler loop runs every second in every worker process; there's no singleton and no advisory lock
- [ ] Workflows have `run_timeout` (default 24 h, max 7 d); the deadline starts when the Run is created
- [ ] An overdue Run is ended with the cancel transaction and finishes `failed` with `failure_reason = timeout`
- [ ] Two concurrent scheduler loops never act on the same Run twice
