# 48: Suspend and resume, and the Delay Node

**What to build:** Workflows can pause for minutes or days without holding a worker, starting with the Delay Node.

**Blocked by:** 24 (Leases, recovery and the crash-fault suite), 19 (Edge states and trigger rules)

**Status:** resolved

- [x] `Suspend(wake_at)` moves a Step to `waiting` with `available_at` set to the wake time
- [x] The claim query picks up `waiting` Steps whose `available_at` has passed, and the executor is called again with `resume.reason = timer`
- [x] The Delay Node completes once resumed
- [x] Waits survive worker restarts (seam B)
- [x] Tests use `advance_time()`, never sleeps

## Comments

- Only failure outcomes spend retry budget, so suspend/resume is free and non-suspending Steps behave as before. `step_runs.resume` (0024) carries the timer resume through deferrals and lease recovery. Delay supports `duration_s` only (no `until`). Resume tokens and spawned children fail as `unsupported_suspend` until tickets 49/51.
- Lead (code review): suspending nodes (Delay, Wait, Approval, Sub-workflow, Loop) default to 1 attempt, as the spec sets for Delay. A worker crash during a resumed Attempt therefore fails the Step `lease_expired` (routable through the Error edge) rather than retrying it.
