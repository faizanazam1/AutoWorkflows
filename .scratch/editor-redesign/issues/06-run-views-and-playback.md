# 06: Run views and canvas playback

**What to build:** A Run plays back on the canvas it belongs to. Test a Workflow from the editor and watch each Node light up with its status while Edges show where the Run went. Click a Node to see that Step's data. The Runs, Failed runs and Approvals pages are rebuilt to match.

**Blocked by:** 01 (Local mode backend and the new API), 03 (Frontend foundation and the editor skeleton)

**Status:** ready-for-agent

**Wave:** 2 (runs in parallel with 04, 05 and 07)

Read `ticket-rules.md`, `spec.md` and `frontend/src/editor/SEAMS.md` first.

## Write set

- **Owns:** `frontend/src/editor/runview/` (the run overlay slot, Test Run controls, the Runs tab), `frontend/src/pages/Run*` (Run page and Runs list), `frontend/src/pages/DeadLetter*` (shown as "Failed runs"), `frontend/src/pages/Approvals*`, `frontend/src/api/runStream*`, and the query modules for runs and approvals.
- **Shared files** (edit only your lines): none beyond the stub pages your tickets replace in the route table.
- **Must not touch:** `frontend/src/editor/canvas/`, `picker/`, `panel/`, `forms/`, `triggers/`, other pages.

## Seams

- You set the **node tile status** for each Node key (ticket 04 draws it) and mark fired Edges through the draft store's overlay state defined by the skeleton. You never edit the Draft.
- You provide the **last Run step data** hook the skeleton declared. Ticket 05 uses it for the panel's input and output panes and for Template autocomplete. The hook returns, for a Node key, the latest Step's input, output, status and Attempts, or nothing.
- Clicking a Node during playback opens ticket 05's panel through the draft store's "node opened" action. Do not render your own Node panel.

## Acceptance criteria

- [ ] "Test workflow" in the editor top bar starts a Test Run of the Draft (flushing pending changes first), with an optional payload editor, and switches the canvas into playback mode. A banner shows the Run's status with Cancel while it is active.
- [ ] During and after the Run, every Node tile shows its status (running, succeeded, failed, skipped, waiting for a Wait or Approval). Fired Edges are highlighted, skipped and upstream-failed ones are dimmed. Loop and Sub-workflow Nodes show their Child Runs as a count with a link.
- [ ] Playback follows the live SSE stream, resumes after a reconnect without duplicating events, and stays connected while a Run is open (no server-side cutoff).
- [ ] Leaving playback returns the canvas to editing. Editing while a Run is shown clears the overlay and says so.
- [ ] A Runs tab inside the editor lists this Workflow's Runs. Opening a past Run plays it back on the canvas, using the Version that Run was pinned to, with a clear label when it differs from the Draft.
- [ ] The Run page shows the timeline of Run events (live), each Step with scrubbed input, output and Attempts with error classes, and actions to cancel, replay from a Step and re-run. Replay and Re-run link to the new Run.
- [ ] The Runs page lists all Runs with filters (status, Workflow, Trigger kind, time) and cursor pagination.
- [ ] "Failed runs" lists failed Runs not yet replayed, with replay from the failing Step.
- [ ] Approvals lists pending Approvals with approve and reject and a comment, shows decided ones, and updates after a decision.
- [ ] The UI says "Run", never "Execution". The Dead-letter queue appears under the label "Failed runs".
- [ ] Behaviour tests cover: playback of a branching Run with a skipped branch, an error-edge Run, reconnect without duplicate events, cancel, replay, and an Approval decision. Screenshots (dark and light) of playback mid-Run, a failed Run, the Runs page and Approvals are attached.
- [ ] All frontend checks in `ticket-rules.md` pass.
