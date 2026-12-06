# 12: Publish, versions, enable, archive and rollback

**What to build:** Authors Publish a Draft as an immutable Workflow Version that becomes active, enable or disable a Workflow, archive it, and roll back by re-publishing an older version.

**Blocked by:** 10 (Workflow Drafts and graph validation), 05 (Audit log)

**Status:** resolved

- [x] Publish validates the Draft, inserts an immutable Workflow Version and sets it active
- [x] Workflow Versions can't be modified after insertion
- [x] Enabling or disabling controls whether Triggers fire (asserted once Triggers exist; stored now)
- [x] Archiving soft-deletes the Workflow
- [x] Re-publishing an older version makes it active again
- [x] Publish, rollback, enable, disable and archive each write an audit entry

## Comments

- Implemented. Rollback re-activates the older version without a new row. Archiving disables and blocks PATCH/publish/enable/rollback (409 `workflow_archived`).
