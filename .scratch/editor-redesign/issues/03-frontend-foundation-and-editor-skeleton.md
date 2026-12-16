# 03: Frontend foundation and the editor skeleton

**What to build:** The app opens straight into a new dark-first shell with a real design system, with no login screens. The editor is split into a skeleton whose three slots, shared draft store and node-type registry let four later tickets build in parallel without editing the same files.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

**Wave:** 1 (runs in parallel with 01 and 02)

Read `ticket-rules.md` and `spec.md` first.

## Write set

- **Owns:** everything under `frontend/` except the generated API files (`frontend/openapi.json`, `frontend/src/api/schema.d.ts`), which ticket 01 regenerates, and `frontend/e2e/`, which ticket 08 owns.
- **Must not touch:** anything outside `frontend/`.

## Seams (the contract you create for tickets 04 to 07)

You are building the interfaces other subagents will fill, so make them explicit, small and stable. Describe them in a short `frontend/src/editor/SEAMS.md` that tickets 04 to 07 read.

- **Editor skeleton:** a layout with named slots **canvas**, **panel** and **run overlay**, and a top bar. Each slot has a placeholder component in its own directory that a later ticket replaces: `editor/canvas/` (ticket 04), `editor/panel/` (ticket 05), `editor/runview/` (ticket 06).
- **Draft store:** one shared store holding the Draft, the selection, the save state and the validation problems, with change history (undo and redo operations exist, ticket 04 binds the keys). All edits go through it. It keeps the autosave and flush-on-leave behaviour the editor has today.
- **Node-type registry:** the canvas node kinds, `draftNode` (ticket 04 replaces the placeholder) and `triggerCard` (ticket 05 replaces the placeholder), each imported from its owner's directory.
- **Node tile status:** a typed status prop with the values `idle`, `running`, `succeeded`, `failed`, `skipped`, `waiting`. Ticket 06 sets it, ticket 04 draws it.
- **Node visuals:** a frontend map from Node type to icon, colour and category, with a generic fallback.
- **Routes and nav:** the final route table and sidebar, with a stub page for every screen a later ticket builds, so no later ticket edits the route table.
- **Query modules:** `api/queries.ts` is split into one module per area (workflows, runs, triggers, credentials, approvals, node types, settings), so each later ticket adds its own module.

## Acceptance criteria

- [ ] Tailwind CSS, Radix UI primitives (shadcn/ui style) and Lucide icons are installed and configured. The plain stylesheet is gone. A small shared set of UI primitives exists: button, input, select, switch, dialog, slide-over, tabs, tooltip, popover, command palette, toast, badge, card, empty state.
- [ ] Dark is the default theme and light is available. The choice follows the operating system until the user chooses, and is remembered in the browser. A theme toggle exists in the shell.
- [ ] The shell has a sidebar (Workflows, Runs, Approvals, Failed runs, Credentials, Settings) and a main area. It has no account menu, no login, sign-up, reset or verification screens, and no guest or verification banners. The routes for them are removed. Opening the app goes to the Workflows page.
- [ ] The frontend no longer calls any authentication endpoint. (Ticket 01 removes them from the API at the same time; the frontend must not depend on their existence either way.)
- [ ] The editor skeleton, draft store, node-type registry, node tile status, node visuals map, route table and split query modules exist as described in "Seams" and are written up in `SEAMS.md`.
- [ ] The existing editor still works end to end through the skeleton (load a Draft, add and move Nodes, autosave, publish, Test Run) using placeholder slot components, so the tree is shippable at every merge.
- [ ] The existing page tests that cover behaviour you moved are rewritten for the new structure. None is deleted without a replacement.
- [ ] Chromium screenshots of the shell (dark and light) and the placeholder editor are attached.
- [ ] All frontend checks in `ticket-rules.md` pass.

## Hand-off

In your report, quote the final `SEAMS.md` so the main agent can paste it into each wave-2 ticket's prompt.
