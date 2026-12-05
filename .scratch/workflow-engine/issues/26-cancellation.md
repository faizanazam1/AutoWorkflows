# 26: Cancellation

**What to build:** Authors cancel a running Run. It's final in the database at once, and workers abort at their next heartbeat.

**Blocked by:** 24 (Leases, recovery and the crash-fault suite), 05 (Audit log)

**Status:** ready-for-agent

- [ ] Cancel is one transaction under the Run lock: the Run and every non-terminal Step become `cancelled`, and running Steps lose their `lease_id`
- [ ] A late completion after cancel changes nothing
- [ ] The worker sees the revoked lease at its next heartbeat and cancels its task
- [ ] No `cancelling` status exists; the Error workflow doesn't fire for cancelled Runs (asserted once ticket 29 lands)
- [ ] Cancellation writes an audit entry
