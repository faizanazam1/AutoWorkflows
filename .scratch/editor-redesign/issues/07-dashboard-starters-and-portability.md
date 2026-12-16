# 07: Dashboard, Starter workflows and portability

**What to build:** The first screen is a useful dashboard. A user sees how their Workflows are doing, starts a new one on an empty canvas, begins from a Starter workflow, and moves Workflows in and out as JSON.

**Blocked by:** 01 (Local mode backend and the new API), 03 (Frontend foundation and the editor skeleton)

**Status:** ready-for-agent

**Wave:** 2 (runs in parallel with 04, 05 and 06)

Read `ticket-rules.md`, `spec.md` and `frontend/src/editor/SEAMS.md` first.

## Write set

- **Owns:** `frontend/src/pages/Workflows*` (the home page), `frontend/src/home/` (new: stats strip, table, Starter workflows gallery, import and export dialogs), `frontend/src/pages/WorkflowVersions*`, and the query module for workflows and starters.
- **Shared files** (edit only your lines): the route table entry for the home page, replacing the stub.
- **Must not touch:** `frontend/src/editor/`, other pages, other query modules.

## Seams

- The overview, export, import, duplicate and Starter workflows endpoints come from ticket 01. Use only their documented shapes, through the regenerated API types.
- "New workflow" creates an empty Workflow and navigates to the editor, where ticket 04's empty-canvas "+" is the first thing the user sees.

## Acceptance criteria

- [ ] The home page shows a stats strip (Runs today, failed Runs today, pending Approvals, each a link to the matching page) above a searchable, sortable table of Workflows.
- [ ] Each row shows the name, an enable switch (with a confirmation when disabling a Workflow that has a waiting Run), the Trigger kinds as icons, the last Run's status and relative time, the 7-day success rate, and a menu with Open, Duplicate, Export, Versions and Archive (with confirmation).
- [ ] "New workflow" opens an empty Workflow in the editor with no naming form first. The name is editable in the editor's top bar, and a new Workflow is named "My workflow" with a number if that name is taken.
- [ ] An empty state (no Workflows yet) shows the Starter workflows gallery with name, one-line description and a small preview of each graph. Choosing a starter creates a Workflow from it and opens it. The same gallery is available from "New workflow".
- [ ] Export downloads a JSON file named after the Workflow. Import accepts a file or pasted JSON, shows the problems the API reports (unknown format version, missing Credential or Body Workflow) in plain words, and opens the new Workflow on success.
- [ ] Duplicate creates a copy named "<name> copy" and opens it.
- [ ] The Versions page lists Versions with the active one marked, shows a read-only view of each graph, and can roll back after confirmation.
- [ ] The table handles loading, error and many-Workflows states (cursor pagination, "Load more").
- [ ] Behaviour tests cover: the stats strip, search, enable and disable, create from a starter, export then import round trip through the stubbed API, and archive confirmation. Screenshots (dark and light) of the populated dashboard, the empty state and the import dialog are attached.
- [ ] All frontend checks in `ticket-rules.md` pass.
