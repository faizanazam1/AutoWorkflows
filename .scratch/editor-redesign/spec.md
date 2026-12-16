# Spec: Local-first rebuild of the editor and app shell

Status: ready-for-agent

Vocabulary follows `GLOSSARY.md`. The decisions in `docs/adr/` still apply unless this spec says otherwise. This spec supersedes the "Decisions that came from the hosted plan" table in ADR-0010 for the rows it resolves below. The main agent (not the tickets) updates the glossary, ADRs and docs after it has verified the work.

## Problem Statement

The app runs locally only, but the current version still looks and behaves like the first step of a hosted public service. The user finds it unappealing and not useful:

- The frontend is plain CSS with no component library, a rule set by the first frontend ticket when the UI was meant to come second. The canvas shows bare text boxes. Node types are picked from a dropdown plus an "Add node" button. The node settings live in a 260 px side column. Starting a Test Run opens a separate page, so the canvas never shows what happened.
- The engine can do far more than the UI lets anyone use. The API has full Trigger management, but no screen creates or edits a Trigger. The Credentials and Settings screens are placeholders that say "not built yet". A user cannot build a Workflow that does something useful without calling the API by hand.
- Product layers built for strangers on a public host are still in the way: sign-up with email verification, password reset, login throttling, a Guest Workspace demo, quotas, fair scheduling, an email recipient restriction, an HTTP policy that blocks `localhost`, and memory and storage budgets sized for a free host. Someone who clones the repository and runs it on their own machine meets all of them.

## Solution

Rebuild the frontend as an n8n-style workflow editor, and remove the hosted-plan constraints that only existed for a public deployment.

The user clones the repository, starts it, and lands directly on a dashboard with no account, login or Workspace picker. They create a Workflow on an empty canvas, add Nodes from a searchable picker, wire them with Edges (including `true`/`false`, `approved`/`rejected` and `error` ports), configure each Node in a large panel that shows the data from the last Run, add Triggers (webhook, schedule, polling, manual) as cards on the canvas, create Credentials, test the Workflow, and watch the Run play back on the same canvas with a status on every Node. They can publish, enable, replay failures, approve pending Approvals, and start from a gallery of Starter workflows.

The engine, queue, Run semantics and row-level security are unchanged. A single Workspace still exists as a hidden internal constant.

## User Stories

Local start
1. As a person who cloned the repository, I want the app to open straight on my workflows with no sign-up or login, so that I can start building in under a minute.
2. As a person running the app, I want it reachable only from my own machine by default, so that nobody else on my network can control it.
3. As a person running the app, I want a web page I happen to visit not to be able to drive my local app, so that having no login is still safe.
4. As a person running the app, I want webhook URLs and Wait resume URLs to keep working from other machines or tunnels, so that real services can call my Workflows.

Dashboard and Workflow management
5. As a user, I want a home page with today's Run count, failure count and pending Approvals, so that I see the state of everything at a glance.
6. As a user, I want a searchable table of my Workflows showing an enable switch, Trigger icons, the last Run's status and time, and a 7-day success rate, so that I can find a Workflow and judge its health.
7. As a user, I want "New workflow" to open an empty canvas immediately, so that I can start building without filling a form first.
8. As a user, I want to duplicate a Workflow, so that I can try a variation safely.
9. As a user, I want to export a Workflow as a JSON file and import one, so that I can back it up or share it.
10. As a new user, I want a gallery of Starter workflows on the empty state and in "New workflow", so that I can see working examples and start from one.
11. As a user, I want to archive a Workflow after confirming, so that it disappears from my list without deleting its history.
12. As a user, I want to open a Workflow's Versions and roll back, so that I can undo a bad Publish.

Canvas
13. As a user, I want Nodes shown as compact tiles with an icon, a colour per Node type and a name underneath, so that a graph is readable at a glance.
14. As a user, I want a "+" on every output port, on every Edge and on an empty canvas that opens a searchable picker grouped by category, so that adding a Node is one gesture.
15. As a user, I want a new Node to connect automatically to the port I clicked "+" on, so that I do not wire it by hand.
16. As a user, I want to insert a Node into the middle of an existing Edge, so that I can extend a graph without rewiring.
17. As a user, I want Condition to show labelled `true` and `false` ports and Approval to show `approved` and `rejected`, so that branching is obvious.
18. As a user, I want the `error` port shown as a small red handle only when I hover a Node or when it is connected, so that the canvas stays clean, and I want a "+" on it to add a failure path.
19. As a user, I want undo and redo, so that a wrong delete or move costs nothing.
20. As a user, I want to copy, paste and duplicate Nodes, including from one Workflow to another, so that I reuse work.
21. As a user, I want to tidy the layout automatically, so that a messy graph becomes readable.
22. As a user, I want a minimap, snap-to-grid and a keyboard-shortcut cheat sheet, so that large graphs stay manageable.
23. As a user, I want validation problems highlighted on the right Nodes and Edges, so that I know what to fix before Publish.
24. As a user, I want the editor to autosave the Draft and show its save state, so that I never lose work.

Triggers
25. As a user, I want the Triggers of a Workflow shown as cards to the left of its Root Nodes, with an icon and a one-line summary, so that I see what starts the Workflow.
26. As a user, I want to add a webhook Trigger and copy its URL, with the token shown only when it is created or rotated, so that I can call it from outside.
27. As a user, I want to add a schedule Trigger by typing a cron expression with a timezone and see it in plain words and its next fire times, so that I get the schedule I meant.
28. As a user, I want to add a polling Trigger and configure the request and the field that identifies a new item, so that new items start Runs.
29. As a user, I want a manual card with a Run button and a payload editor, so that I can start a published Workflow by hand.
30. As a user, I want to enable and disable a Trigger and see why one was disabled, so that I can fix it.

Node configuration
31. As a user, I want a double-click on a Node to open a large panel with Parameters and Settings tabs, so that I can configure it comfortably.
32. As a user, I want the panel to show the Node's input and output from the last Run beside its configuration, so that I can build with real data.
33. As a user, I want template fields to autocomplete the `trigger` data and the output of upstream Nodes, with the shape of the last Run's data, so that I write correct Expressions.
34. As a user, I want to rename a Node and have every Template reference updated, so that renaming is safe.
35. As a user, I want to pick a Credential in a Node and create one without leaving the panel, so that setup is not interrupted.
36. As a user, I want retry, timeout and error-handling settings in the Settings tab, so that reliability is configured where the Node is.

Credentials and Settings
37. As a user, I want a Credentials page to create, edit and delete Credentials of every kind (bearer, header, basic, query, Discord webhook, SMTP), with secrets never shown again after saving, so that I keep secrets safe.
38. As a user, I want a Settings page with the Error workflow picker, theme, retention days and an About box with version and health, so that the few global settings are in one place.
39. As a user, I want a dark theme by default and a light theme, following my operating system unless I choose, so that the app is comfortable at any time.

Runs
40. As a user, I want a Test Run from the editor to play back on the same canvas, with a status badge on every Node (running, succeeded, failed, skipped, waiting) and fired Edges highlighted, so that I see what happened where it happened.
41. As a user, I want to click a Node during or after a Run and see that Step's input, output and Attempts, so that I can debug in place.
42. As a user, I want a Runs tab inside the editor and a global Runs page with filters, so that I find a Run from either place.
43. As a user, I want to cancel, replay from a Step and re-run, from the Run view, so that I recover from failures.
44. As a user, I want a Failed runs page listing failed Runs not yet replayed, so that nothing is lost.
45. As a user, I want pending Approvals listed with approve and reject and a comment, so that I can decide quickly.
46. As a user, I want the live timeline to stay connected as long as the Run is open, so that long Runs do not drop their stream.

Email and HTTP
47. As a user, I want the Email node to send over SMTP to any recipient, and a local mail catcher in the compose setup, so that I can build and see email Workflows without a provider account.
48. As a user, I want the HTTP node to call `localhost` and private addresses on any port by default, so that I can automate my own local services.
49. As a security-minded user, I want an opt-in setting for the strict outbound policy, so that I can turn the old rules back on.

Engine limits
50. As a user running the app on my own machine, I want no per-Workspace quotas, fair scheduling, memory watchdog or storage budget, and normal concurrency and connection settings, so that my machine's capacity is the only limit.

## Implementation Decisions

Scope and shape
- The work is frontend-led. The engine, the Postgres queue, Run semantics, Edge states and Trigger rules are unchanged. Backend changes are limited to removing hosted-plan constraints and adding small endpoints the new UI needs.
- The project is local only. Nothing in this spec adds deployment configuration.

Accounts and Workspaces
- The identity layer is deleted: sign-up, login, email verification, password reset, login throttling, the Guest Workspace demo, sessions, one-time email tokens, API keys, and the owner/editor/viewer roles. A forward migration drops the tables; old migrations are not edited.
- Exactly one Workspace exists, created at first start and never shown in the UI. Row-level security, composite tenant foreign keys, the two database roles and the tenant-guard tests stay (ADR-0005).
- Every request resolves to a fixed local owner. The existing request-context dependency names stay as the seam, so routes need no edits; they simply stop reading cookies and keys. Audit rows and Approval decisions record "local" as the actor.
- The glossary's Guest Workspace term and the "Workspace editor" wording in Approval are removed or reworded by the main agent after verification.

Browser safety
- Writes keep the custom request-header requirement, which forces a CORS preflight, and the API sends no CORS headers.
- A Host-header allowlist (`localhost`, `127.0.0.1`, `[::1]`, extendable by a setting) protects the `/api` routes and the SPA against DNS rebinding. Webhook intake and Wait resume URLs are exempt so tunnels keep working.
- The compose port mapping binds to `127.0.0.1`. The `X-Forwarded-For` trust left over from the hosted plan is removed.

Hosted-plan machinery removed
- Quotas, fair scheduling, the platform email budget, the process-memory watchdog, the storage budget and the space guard are removed. Retention stays as a setting, with a default of 30 days. Worker concurrency, connection pools and Postgres settings return to ordinary defaults.
- Outbound rate limits stay only for destinations that enforce their own limits (Discord, and HTTP hosts where the Node asks for it).
- The SSE streams are no longer closed by the server on a timer.
- Email is sent over SMTP to any recipient, configured by a Credential, and the compose file gains a local mail catcher. The Brevo path stays as an option.
- The HTTP node's network policy defaults to permissive (localhost, private addresses, any port). The strict policy is an opt-in setting; the policy object already exists.
- Kept unchanged: the Postgres queue (ADR-0001), no scheduler singleton (ADR-0004), the SPA served on the API's origin with a dev proxy for development (ADR-0006), graceful shutdown, the keyring and key rotation, `AW_ROLE`.

Backend additions
- A workflow overview endpoint that returns, per Workflow, its Trigger kinds, the last Run's status and time, and a 7-day success rate, plus a stats summary (Runs today, failures, pending Approvals).
- Workflow export and import (a versioned JSON document containing the Draft only, never Credentials or Trigger tokens), and duplicate.
- A Starter workflows list, reusing the existing sample Workflows, independent of the removed guest demo.
- A Credential kinds endpoint describing each kind's fields, so the UI form is generated and the SMTP kind appears without a frontend change.
- A system endpoint with version and health for the About box.
- The OpenAPI types for the frontend are regenerated once, by the identity-removal ticket, before the UI tickets that consume them start.

Frontend foundation
- Styling stack: Tailwind CSS, Radix UI primitives in the shadcn/ui style, and Lucide icons. This reverses the original "plain CSS, no component library" convention. React Flow, TanStack Query, react-jsonschema-form and the generated API types stay.
- Dark-first theme with a light theme; the default follows the operating system; the choice is stored in the browser.
- The UI says "Run", never "Execution". The Dead-letter queue view is labelled "Failed runs". The gallery is called "Starter workflows" because "Template" is already a glossary term for `{{ }}` values.
- The sidebar is Workflows, Runs, Approvals, Failed runs, Credentials, Settings. The Audit log has no UI.
- Desktop only. No mobile or tablet layout.

Editor structure (seams for parallel work)
- The editor is a skeleton with three named slots (canvas, side panel, run overlay) and a shared draft store with change history. The skeleton, the store and the node-type registry are created first, so later tickets fill their own slots without editing each other's files.
- A Node tile accepts a status prop defined by the skeleton; Run playback sets it, and the canvas draws it.
- Trigger cards are a second canvas node kind registered in the node-type registry. They are visual only: they are not graph Nodes, they never appear in the Draft's graph, and the engine and schema do not change. They talk to the Trigger API.
- Node icon and colour per Node type live in a frontend map with a generic fallback, so new Node types do not need a backend change to look right.
- The query hooks are split into one module per area, so tickets add their own module and none edits a shared one.

Editor behaviour
- Adding a Node: "+" on an output port, on an Edge or on the empty canvas opens a picker drawer with search and categories Flow (Condition, Loop, Sub-workflow), Data (Transform), Network (HTTP), Communication (Email, Discord) and Wait (Delay, Wait, Approval). The new Node connects to the port the "+" came from. "Continue on error" becomes the "+" on the `error` port.
- Selecting a Node shows a small floating toolbar (run, delete, add error path). A double-click opens the slide-over panel with Parameters and Settings tabs, the generated config form, the credential picker with create-new, Template autocomplete, and input and output data from the last Run.
- Run playback uses the existing per-Step Run events over SSE. No engine change is needed.
- Out of scope in the editor: sticky notes, disabling a Node, pinned test data, mobile layouts.

Delivery
- Eight tickets in three waves, each owning its own directories (see the ticket headers). Migrations: the identity-removal ticket owns revision `0036`; the hosted-plan-removal ticket owns `0037` onward. Each subagent works in its own git worktree; the main agent merges into the development branch, verifies, and updates the documentation.

## Testing Decisions

- A good test checks behaviour a user or client can observe, not implementation details. Backend tests go through the HTTP API, webhook and resume endpoints, and database state read through the API; the database is never mocked and time moves with `db.advance_time` (existing conventions). Frontend tests use Testing Library against rendered pages and components. No snapshot tests.
- Backend seams stay as they are: the HTTP API and the existing fixtures. The tenancy catalog and cross-tenant tests must keep passing after the identity layer is removed.
- Frontend seam: the rendered page or component, with the existing fetch and EventSource stubs. Each rebuilt component has its tests rewritten with it, because the old tests are tied to the old markup.
- One Playwright flow against the composed app: open the app with no login, create a Workflow, add Nodes from the picker, wire them, run a Test Run, and see the status badges on the canvas. It replaces the old guest-demo smoke test.
- Visual checks: each UI ticket attaches Chromium screenshots (desktop, dark and light), and the final ticket does a comparison pass against the intended n8n look.
- Prior art: the existing API tests under `tests/api` and `tests/triggers`, the tenancy tests under `tests/tenancy`, and the frontend page tests such as the Run page and editor page tests.

## Out of Scope

- Deployment of any kind (ADR-0010).
- Deleting multi-tenancy, row-level security or the two-role split. Revisit as its own decision if it blocks a feature.
- LLM and AI-agent Nodes, OAuth app integrations, sticky notes, disabling Nodes, pinned test data, mobile layouts, an Audit log screen.
- New engine behaviour: the Run model, Trigger rules, retries and recovery do not change.
- Documentation work inside tickets. The main agent updates `GLOSSARY.md`, the ADRs, `docs/local.md`, the design doc and the README after verification.

## Further Notes

- Candidate ADRs for the main agent to write after verification: the Tailwind/Radix/Lucide reversal of the plain-CSS convention; the no-accounts local mode (supersedes the account rows of ADR-0010's table); Trigger cards as a visual-only construct.
- Glossary changes to make after verification: remove Guest Workspace; reword Approval ("the user", not "Workspace editor"); note that a single Workspace exists; consider UI terms only if they are used in domain discussion (Trigger card, Starter workflow).
- The old frontend tickets 42 to 47 and 55 describe the screens being replaced. They stay as history.
