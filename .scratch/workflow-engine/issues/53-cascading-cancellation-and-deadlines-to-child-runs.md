# 53: Cascading cancellation and deadlines to Child Runs

**What to build:** Cancelling or timing out a parent stops its Child Runs too, without deadlocks.

**Blocked by:** 51 (Sub-workflow Node and Child Runs), 31 (Jobs queue, retention and space guard), 27 (Scheduler loop and Run timeouts)

**Status:** resolved

- [x] Cancelling a parent marks the Loop or Sub-workflow Step `cancelled` and enqueues a `cancel_run` Job per running child
- [x] Each `cancel_run` Job locks only its child; a late child completion finds the parent Step terminal and does nothing
- [x] A parent timeout cascades the same way
- [x] A seam B concurrency test of cancel racing child completions shows no deadlocks

## Comments

- Lead: the cascade lives in `end_run`, so every ending path (API cancel, timeout, retention) enqueues one `cancel_run` Job per open Child Run (dedupe key `cancel_run:{child_id}`). The parent never locks a child; each Job locks only its child. A late child completion finds the parent Step terminal and does nothing (`wake_parent`).
- The Loop Node (ticket 52) must use the same path for `fail_fast`.
