# 41: Fair scheduling

**What to build:** One noisy Workspace can't starve the others.

**Blocked by:** 24 (Leases, recovery and the crash-fault suite)

**Status:** resolved

- [x] Spike first: confirm `FOR UPDATE SKIP LOCKED` inside a LATERAL subquery behaves correctly, and record the result
- [x] The claim query takes at most one Step per Workspace per round, ordered by `last_claimed_at`, and only from Workspaces under `max_running_steps` (default 3)
- [x] The `running_steps` counters are corrected for drift every minute by the scheduler loop
- [x] A test with one flooding Workspace and one quiet Workspace shows bounded queue lag for the quiet one

## Comments

- Lead: spike result in `docs/agents/spike-lateral-skip-locked.md`. The naive LATERAL shape locks one Step per Workspace (kept as a strict xfail test); production uses a MATERIALIZED CTE of Workspaces with the LATERAL pick under LIMIT 1.
- Lead: the API role may now update only `name, kind, settings, error_workflow_id, last_activity_at` on workspaces (migration 0033), so a tenant cannot raise its own cap. Runs ended by the API flag running Steps `pending_slot_release`, and the next scheduler tick returns those slots (about 1 s later).
- Known: if another claim takes a Workspace's last slot between the pick and the re-check, a claim returns nothing and the worker waits for a notify or 5 s. The claim sorts all Workspaces per call (O(W log W)); measure in ticket 57.
- Lead fix: the cap test waited with `timeout=0` and flaked under load; it now waits for the first claim to finish.
