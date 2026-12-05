# 31: Jobs queue, retention and space guard

**What to build:** System work that isn't a Step gets its own `jobs` table on the shared Queue interface. Its first Job, `prune`, keeps storage inside the free database's cap.

**Blocked by:** 24 (Leases, recovery and the crash-fault suite), 08 (Guest Workspace and claiming it)

**Status:** ready-for-agent

- [ ] The `jobs` table uses the same Queue interface, claim pattern and leases as Steps; workers drain Steps first
- [ ] The hourly `prune` Job deletes finished Root Runs older than 7 days, cascading, in batches of 1,000
- [ ] Guest Workspaces inactive for 24 h have their non-terminal Runs cancelled, then are deleted on a later pass
- [ ] Above 70% of `DB_STORAGE_BUDGET`, retention drops to 2 days and no new Guest Workspaces are created; above 90%, new Runs get 503
