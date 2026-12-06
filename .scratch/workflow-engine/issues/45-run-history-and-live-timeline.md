# 45: Run history and the live timeline

**What to build:** Authors see what happened in every Run, watch Runs live, and recover from failures in the UI.

**Blocked by:** 42 (Frontend shell and auth screens), 14 (Run events and live SSE), 26 (Cancellation), 28 (Replay, Re-run and Lineage keys)

**Status:** resolved

- [x] The Run history lists status, Trigger, start time and duration
- [x] The Run view shows the live timeline over SSE (reconnecting with resume), Steps with scrubbed input and output, and Attempts with error classes
- [x] Cancel, Replay and Re-run actions are available
- [x] The Dead-letter queue view lists failed Runs that haven't been replayed

## Comments

- Lead: added `GET /runs` (workspace-wide history, filterable by status and workflow) for the history page. The Dead-letter view uses the existing `GET /dead-letter`. The Run view does not link a Child Run to its parent yet.
