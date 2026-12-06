# 55: Version history UI and the Body Workflow banner

**What to build:** Authors browse versions, roll back from the UI, and learn when a Body Workflow has changed.

**Blocked by:** 43 (Visual editor canvas), 51 (Sub-workflow Node and Child Runs)

**Status:** resolved

- [x] The version history lists published versions with author and time
- [x] Rolling back from the UI re-publishes the chosen version
- [x] The editor shows a banner when a referenced Body Workflow has a newer active version than the one pinned

## Comments

- Lead: rollback re-points `active_version_id` at the chosen version (existing API) rather than creating a new version; the UI follows it. The versions list now carries `created_by_email`. New `GET /workflows/{id}/body-updates`; the banner names only bodies whose active version is newer than the pinned one.
