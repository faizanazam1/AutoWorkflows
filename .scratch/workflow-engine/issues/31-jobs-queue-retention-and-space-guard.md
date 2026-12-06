# 31: Jobs queue, retention and space guard

**What to build:** System work that isn't a Step gets its own `jobs` table on the shared Queue interface. Its first Job, `prune`, keeps storage inside the free database's cap.

**Blocked by:** 24 (Leases, recovery and the crash-fault suite), 08 (Guest Workspace and claiming it)

**Status:** resolved

- [x] The `jobs` table uses the same Queue interface, claim pattern and leases as Steps; workers drain Steps first
- [x] The hourly `prune` Job deletes finished Root Runs older than 7 days, cascading, in batches of 1,000
- [x] Guest Workspaces inactive for 24 h have their non-terminal Runs cancelled, then are deleted on a later pass
- [x] Above 70% of `DB_STORAGE_BUDGET`, retention drops to 2 days and no new Guest Workspaces are created; above 90%, new Runs get 503

## Comments

- Global `jobs` and `system_state` tables; workers claim Jobs only when no Step is claimable; idle workers enqueue the hourly prune (dedupe key). Guest deletion is two-pass across hours. Lead changes: prune cancels through `runs.end_run`; the size override reads only `AW_TEST_ONLY_DB_STORAGE_USED_BYTES`. A Job handler error fails the Job without retry. Untested: Job lease recovery after a crash, the 0023 downgrade.
- Lead (code review): Jobs are not retried. A failed `cancel_run` leaves the child running until its own deadline (never later than the parent's); a failed `loop_refill` leaves the Loop Step waiting until the Run's deadline. Both are logged.
- Lead (code review): a Guest Workspace whose Triggers keep starting Runs can have its deletion delayed, because deletion requires no open Run when the hourly pass looks.
