# 45: Run history and the live timeline

**What to build:** Authors see what happened in every Run, watch Runs live, and recover from failures in the UI.

**Blocked by:** 42 (Frontend shell and auth screens), 14 (Run events and live SSE), 26 (Cancellation), 28 (Replay, Re-run and Lineage keys)

**Status:** ready-for-agent

- [ ] The Run history lists status, Trigger, start time and duration
- [ ] The Run view shows the live timeline over SSE (reconnecting with resume), Steps with scrubbed input and output, and Attempts with error classes
- [ ] Cancel, Replay and Re-run actions are available
- [ ] The Dead-letter queue view lists failed Runs that haven't been replayed
