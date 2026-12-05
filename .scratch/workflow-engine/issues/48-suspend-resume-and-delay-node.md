# 48: Suspend and resume, and the Delay Node

**What to build:** Workflows can pause for minutes or days without holding a worker, starting with the Delay Node.

**Blocked by:** 24 (Leases, recovery and the crash-fault suite), 19 (Edge states and trigger rules)

**Status:** ready-for-agent

- [ ] `Suspend(wake_at)` moves a Step to `waiting` with `available_at` set to the wake time
- [ ] The claim query picks up `waiting` Steps whose `available_at` has passed, and the executor is called again with `resume.reason = timer`
- [ ] The Delay Node completes once resumed
- [ ] Waits survive worker restarts (seam B)
- [ ] Tests use `advance_time()`, never sleeps
