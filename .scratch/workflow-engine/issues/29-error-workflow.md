# 29: Error workflow

**What to build:** Owners name an Error workflow that runs once for every failed Root Run.

**Blocked by:** 21 (Error edges and the Dead-letter queue view), 12 (Publish, versions, enable, archive and rollback)

**Status:** resolved

- [x] The Workspace setting `error_workflow_id` must point to a published Workflow
- [x] When a Root Run finishes `failed`, the same transaction creates an Error workflow Run with the spec's payload and the key `error:{run_id}`
- [x] A failed Run of the Error workflow itself never fires it
- [x] Cancelled Runs don't fire it

## Comments

- Payload uses the spec's field names. Firing requires the Error workflow to be enabled, non-archived and published; otherwise (and on quota/concurrency refusal) a warning log event is written on the failed Run (lead change: no silent drop). Lock order: failed Run → own Workflow → Error workflow. Tickets 26/27: any new path that fails a Root Run must call `fire_error_workflow`; the cancel test is skipped until ticket 26.
