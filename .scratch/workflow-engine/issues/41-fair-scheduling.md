# 41: Fair scheduling

**What to build:** One noisy Workspace can't starve the others.

**Blocked by:** 24 (Leases, recovery and the crash-fault suite)

**Status:** ready-for-agent

- [ ] Spike first: confirm `FOR UPDATE SKIP LOCKED` inside a LATERAL subquery behaves correctly, and record the result
- [ ] The claim query takes at most one Step per Workspace per round, ordered by `last_claimed_at`, and only from Workspaces under `max_running_steps` (default 3)
- [ ] The `running_steps` counters are corrected for drift every minute by the scheduler loop
- [ ] A test with one flooding Workspace and one quiet Workspace shows bounded queue lag for the quiet one
