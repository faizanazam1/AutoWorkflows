# 53: Cascading cancellation and deadlines to Child Runs

**What to build:** Cancelling or timing out a parent stops its Child Runs too, without deadlocks.

**Blocked by:** 51 (Sub-workflow Node and Child Runs), 31 (Jobs queue, retention and space guard), 27 (Scheduler loop and Run timeouts)

**Status:** ready-for-agent

- [ ] Cancelling a parent marks the Loop or Sub-workflow Step `cancelled` and enqueues a `cancel_run` Job per running child
- [ ] Each `cancel_run` Job locks only its child; a late child completion finds the parent Step terminal and does nothing
- [ ] A parent timeout cascades the same way
- [ ] A seam B concurrency test of cancel racing child completions shows no deadlocks
