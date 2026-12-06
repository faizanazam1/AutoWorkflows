# AutoWorkflows

A workflow engine with a visual editor. Workflows are graphs of Nodes; each Run is durable, and
every Step's status and output is recorded in an append-only event log that the UI streams live.

## Try it

- **Live demo:** the link will be added after deployment.
- **Locally:** `docker compose up --build`, then open http://localhost:8000 and choose "Try the
  demo". You get a Guest Workspace with sample Workflows. Open one, press "Test run", and follow
  the run's timeline. The samples need no credentials, email or network access.

## Tests

- `make test` runs the Python and frontend suites (`uv run pytest`, `npm test`).
- `npm run e2e` in `frontend/` runs the Playwright smoke test against a running app on
  http://localhost:8000 (set `SMOKE_BASE_URL` for another origin). Set
  `PLAYWRIGHT_CHROMIUM_PATH` to use an installed Chromium instead of the Playwright one.
  CI runs it after `docker compose up --build`.
