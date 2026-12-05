# 29: Error workflow

**What to build:** Owners name an Error workflow that runs once for every failed Root Run.

**Blocked by:** 21 (Error edges and the Dead-letter queue view), 12 (Publish, versions, enable, archive and rollback)

**Status:** ready-for-agent

- [ ] The Workspace setting `error_workflow_id` must point to a published Workflow
- [ ] When a Root Run finishes `failed`, the same transaction creates an Error workflow Run with the spec's payload and the key `error:{run_id}`
- [ ] A failed Run of the Error workflow itself never fires it
- [ ] Cancelled Runs don't fire it
