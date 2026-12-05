# 05: Audit log

**What to build:** Workspace owners can see who changed what. Audit entries are written in the same transaction as the change they record. This ticket delivers the mechanism, a read-only API, and its first event: a Workspace settings change.

**Blocked by:** 04 (Workspaces with RLS and tenant guards)

**Status:** ready-for-agent

- [ ] An audit entry records workspace, actor (user or API key), action, target type and id, a diff summary, and the time
- [ ] Changing Workspace settings writes an audit entry in the same transaction; if the change rolls back, so does the entry
- [ ] `GET` on the audit log returns entries for the current Workspace only, with cursor pagination
- [ ] The audit table passes the tenant guard tests
