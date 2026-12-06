# 27: Scheduler loop and Run timeouts

**What to build:** Every worker process runs a scheduler loop (ADR-0004). Its first job is enforcing Run timeouts.

**Blocked by:** 26 (Cancellation)

**Status:** resolved

- [x] The scheduler loop runs every second in every worker process; there's no singleton and no advisory lock
- [x] Workflows have `run_timeout` (default 24 h, max 7 d); the deadline starts when the Run is created
- [x] An overdue Run is ended with the cancel transaction and finishes `failed` with `failure_reason = timeout`
- [x] Two concurrent scheduler loops never act on the same Run twice

## Comments

- Lead: the deadline starts at Admission, not at creation. A queued Run has no Steps and no deadline; its clock starts when it is admitted (`runs/admission.py`). This deviates from the wording above on purpose: a Run held at the concurrency cap would otherwise time out before it ever ran.
- Lead: the overdue sweep and finalize both take the Run lock first, then the Workflow lock. Concurrent finalizes of one Workflow deadlocked (a FOR KEY SHARE lock from the foreign-key check upgraded to FOR UPDATE). Fixed by locking the Workflow row `FOR NO KEY UPDATE` everywhere (admission, error workflow, webhook intake, PATCH). Covered by `test_concurrent_finalizes_of_one_workflow_admit_without_deadlock`.
