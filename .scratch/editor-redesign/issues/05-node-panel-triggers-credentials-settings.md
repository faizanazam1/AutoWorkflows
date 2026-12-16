# 05: Node panel, Triggers, Credentials and Settings

**What to build:** A user can configure everything a Workflow needs without leaving the app. Double-clicking a Node opens a large panel with its configuration beside real data, Triggers appear as cards on the canvas and can be created and edited there, and the Credentials and Settings pages exist.

**Blocked by:** 01 (Local mode backend and the new API), 03 (Frontend foundation and the editor skeleton)

**Status:** ready-for-agent

**Wave:** 2 (runs in parallel with 04, 06 and 07)

Read `ticket-rules.md`, `spec.md` and `frontend/src/editor/SEAMS.md` first.

## Write set

- **Owns:** `frontend/src/editor/panel/`, `frontend/src/editor/forms/` (the generated config forms, widgets and Template autocomplete), `frontend/src/editor/triggers/` (new, Trigger cards and Trigger editors), `frontend/src/pages/CredentialsPage*` and `SettingsPage*` (new), `frontend/src/credentials/` (new), and the query modules for triggers, credentials, settings and the system endpoint.
- **Shared files** (edit only your lines): the `triggerCard` entry of the node-type registry, and the route table entries for your two stub pages (already present, replace the stubs).
- **Must not touch:** `frontend/src/editor/canvas/`, `picker/`, `history/`, `runview/`, other pages, other query modules.

## Seams

- Ticket 04 emits "node opened" through the draft store when a Node is double-clicked. You render the panel in the panel slot.
- Trigger cards are canvas nodes of kind `triggerCard`, supplied by your code through the registry. They are **not** part of the Draft's graph and must never be written into it. Their position is stored in the editor's local view state for the Workflow (not in the Draft). Ticket 04 renders them and lets Edges start from them.
- Ticket 06 supplies the last Run's Step data through a hook defined in the skeleton. Use it for the panel's input and output panes, and for Template autocomplete data. Until it merges, the placeholder returns nothing and the panes show an empty state.

## Acceptance criteria

- [ ] Double-clicking a Node opens a slide-over panel with a Parameters tab (the generated config form, restyled with the new primitives) and a Settings tab (retries, timeout, and the error-handling shortcut where the Node type has them). The panel has the Node's name (rename rewrites every Template reference, as today), a delete action and a close action.
- [ ] A side-by-side layout shows the form beside Input and Output panes. The panes show the last Run's data for this Node as a collapsible JSON tree with copy, and a clear empty state when there is no Run yet.
- [ ] Template fields autocomplete `trigger`, and `steps.<key>.output` for upstream Nodes. When last-Run data exists, completion follows its real shape. Invalid Expressions are underlined with the server's message.
- [ ] A Credential picker appears wherever a config field takes a Credential, filtered to compatible kinds, with "Create new" opening a dialog that saves and selects the new Credential without closing the panel.
- [ ] Trigger cards sit to the left of the Root Nodes: icon, kind, one-line summary (the webhook path, the cron in words, the poll URL), an enable switch, and a disabled badge with the reason when the Trigger disabled itself.
- [ ] A "Add trigger" control offers webhook, schedule and polling. A webhook editor shows the URL with copy, and the token only on create and rotate. A schedule editor takes a cron expression and timezone and shows it in plain words with the next five fire times, and refuses an invalid or too-frequent expression with the server's message. A polling editor takes the request and the item-identity field. Triggers can be deleted after confirmation.
- [ ] A manual card with a Run button opens a payload editor and starts a manual Run of the published Workflow, then links to the Run. It explains when the Workflow has no published Version.
- [ ] The Credentials page lists Credentials (name, kind, last updated, never the secret), and creates, edits and deletes them. The form is generated from the Credential kinds endpoint, so SMTP and Discord webhook work without special code. A secret field shows as set and can be replaced, never revealed. Deleting a Credential in use shows what uses it.
- [ ] The Settings page has the Error workflow picker, the theme choice, the retention days (read-only if the API does not allow changing it), and an About box with version and health from the system endpoint.
- [ ] Behaviour tests cover: opening the panel and editing config, creating a Credential from inside a Node, adding each Trigger kind, the cron preview, and the Settings Error workflow save. Screenshots (dark and light) of the panel, a canvas with Trigger cards, and both pages are attached.
- [ ] All frontend checks in `ticket-rules.md` pass.
