# 26: Cancellation

**What to build:** Authors cancel a running Run. It's final in the database at once, and workers abort at their next heartbeat.

**Blocked by:** 24 (Leases, recovery and the crash-fault suite), 05 (Audit log)

**Status:** resolved

- [x] Cancel is one transaction under the Run lock: the Run and every non-terminal Step become `cancelled`, and running Steps lose their `lease_id`
- [x] A late completion after cancel changes nothing
- [x] The worker sees the revoked lease at its next heartbeat and cancels its task
- [x] No `cancelling` status exists; the Error workflow doesn't fire for cancelled Runs (asserted once ticket 29 lands)
- [x] Cancellation writes an audit entry

## Comments

- Shared helper `runs.end_run(status, failure_reason)` (Run lock first, Steps/Attempts cancelled, queued Runs admitted, never fires the Error workflow); ticket 27 reuses it for timeouts. Repeat cancel of a cancelled Run is 200 with no audit; other terminal statuses 409. 0022 lets a cancelled Run have no deadline (cancelled while queued). Buffered executor logs may still flush after cancel.
