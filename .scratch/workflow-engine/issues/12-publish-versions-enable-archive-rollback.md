# 12: Publish, versions, enable, archive and rollback

**What to build:** Authors Publish a Draft as an immutable Workflow Version that becomes active, enable or disable a Workflow, archive it, and roll back by re-publishing an older version.

**Blocked by:** 10 (Workflow Drafts and graph validation), 05 (Audit log)

**Status:** ready-for-agent

- [ ] Publish validates the Draft, inserts an immutable Workflow Version and sets it active
- [ ] Workflow Versions can't be modified after insertion
- [ ] Enabling or disabling controls whether Triggers fire (asserted once Triggers exist; stored now)
- [ ] Archiving soft-deletes the Workflow
- [ ] Re-publishing an older version makes it active again
- [ ] Publish, rollback, enable, disable and archive each write an audit entry
