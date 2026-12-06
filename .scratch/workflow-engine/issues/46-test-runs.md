# 46: Test Runs

**What to build:** Authors try a Draft from the editor before publishing.

**Blocked by:** 43 (Visual editor canvas), 13 (Engine tracer bullet)

**Status:** resolved

- [x] "Test run" snapshots the Draft as a hidden `kind=test` Workflow Version, deduplicated by content hash
- [x] Test Runs execute like normal Runs and appear in the editor with the live timeline
- [x] Test versions don't appear in version history

## Comments

- Test Runs are ordinary Runs on a hidden `kind=test` version (deduped by a partial unique index); they count against caps and quotas and do not need the Workflow enabled. Replays of test runs stay on their test version. The editor polls run status every second; the live SSE timeline is ticket 45.
