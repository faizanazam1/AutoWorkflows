# 08: Integration flow and visual QA

**What to build:** Proof that the pieces work together in the real app. One browser flow runs the composed app from a fresh start to a played-back Test Run, and a review pass makes the whole UI look like one finished product.

**Blocked by:** 01 (Local mode backend and the new API), 02 (Remove the hosted-plan machinery), 03 (Frontend foundation and the editor skeleton), 04 (Canvas tiles, node picker and editing power), 05 (Node panel, Triggers, Credentials and Settings), 06 (Run views and canvas playback), 07 (Dashboard, Starter workflows and portability)

**Status:** ready-for-agent

**Wave:** 3

Read `ticket-rules.md` and `spec.md` first. This ticket starts from a tree where the main agent has merged tickets 01 to 07.

## Write set

- **Owns:** `frontend/e2e/` and `.scratch/editor-redesign/screenshots/08/`.
- **May fix** small defects anywhere in `frontend/src/` when the fix is a few lines and local to one component (spacing, a missing label, a wrong colour, a focus bug). Anything bigger goes in the hand-off report under "Needs from another ticket" for the main agent to route.
- **Must not touch:** backend code, other tickets' tests (except to repair one a small fix broke).

## Acceptance criteria

- [ ] A Playwright flow replaces the old guest-demo smoke test. It starts the composed app on a fresh database, opens it with no login, creates a Workflow, adds a webhook Trigger, adds an HTTP Node, a Condition and two more Nodes from the picker (using "+" on a port and on an Edge), wires an error path, configures the Nodes in the panel, runs a Test Run, and asserts the status badges on the canvas, a skipped branch, and that clicking a Node shows its Step data.
- [ ] A second short flow creates an `smtp` Credential against the local mail catcher, sends an email from an Email Node in a Test Run, and checks the message arrived.
- [ ] A third short flow checks that a request to `/api` with a foreign Host header is refused and that a webhook URL still accepts a call with any Host header.
- [ ] The flows run with `--trace off` by default and pass reliably on three consecutive runs.
- [ ] A visual QA pass covers every page and the editor in dark and light themes, at 1440 px and 1920 px wide. For each, look at the screenshot and list what is wrong. Fix what the write set allows (spacing, alignment, colour contrast, focus rings, empty and loading states, icon consistency, truncation of long names, scroll behaviour of the canvas and panel). Compare against the n8n editor's look and feel for tile shape, picker, panel and playback, and say where it falls short.
- [ ] Contrast of text and of status badges meets WCAG AA in both themes, and every control is reachable and operable with the keyboard.
- [ ] A clean-clone check: from a fresh checkout, `docker compose up` starts the app and the mail catcher, and the first page opens on the dashboard with no setup. Report the exact commands and what you saw.
- [ ] All backend and frontend checks in `ticket-rules.md` pass.

## Hand-off

Besides the standard report, give a prioritised list of remaining visual and usability problems, each marked fixed or not fixed and why.
