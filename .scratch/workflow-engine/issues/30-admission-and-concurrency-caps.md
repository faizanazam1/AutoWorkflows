# 30: Admission and concurrency caps

**What to build:** Authors cap how many Runs of a Workflow run at once, choosing to queue or drop the rest.

**Blocked by:** 13 (Engine tracer bullet)

**Status:** ready-for-agent

- [ ] Workflows have `max_concurrent_runs` (default unlimited) and `on_limit: queue | drop`
- [ ] Admission happens under the Workflow row lock; a queued Run is one row, and its Steps are inserted at Admission
- [ ] Finalizing a Run admits the oldest queued Run of the same Workflow, with lock order Run → Workflow
- [ ] With `drop`, an over-limit Run isn't created, and the caller is told why
