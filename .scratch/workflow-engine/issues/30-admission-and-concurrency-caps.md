# 30: Admission and concurrency caps

**What to build:** Authors cap how many Runs of a Workflow run at once, choosing to queue or drop the rest.

**Blocked by:** 13 (Engine tracer bullet)

**Status:** resolved

- [x] Workflows have `max_concurrent_runs` (default unlimited) and `on_limit: queue | drop`
- [x] Admission happens under the Workflow row lock; a queued Run is one row, and its Steps are inserted at Admission
- [x] Finalizing a Run admits the oldest queued Run of the same Workflow, with lock order Run → Workflow
- [x] With `drop`, an over-limit Run isn't created, and the caller is told why

## Comments

- The Workflow columns already existed (0006); `0016_admission` makes `deadline_at` nullable for queued Runs and adds the index. Admission tops up on create, finalize and cap change. Lock order Run → Workflow → queued Run (engine-design.md). Child Runs bypass the cap. Tickets 26/27 must call `admit_queued` after their own finalize. The finalize-vs-create race has no deterministic test.
