# AutoWorkflows

A workflow engine with an n8n-style visual editor. Workflows are graphs of Nodes (HTTP,
Transform, Condition, Delay, Wait, Approval, Loop, Sub-workflow, Email, Discord, Slack, Telegram,
AI, Google Sheets). Each Run is
durable: its Steps are queued in Postgres, retried with backoff, and recovered after a crash, and
every Step's status and output is recorded in an append-only event log that the UI streams live.

It runs locally, on your own machine ([ADR-0010](docs/adr/0010-local-only-no-deployment.md)),
with no login: you open it and start building
([ADR-0012](docs/adr/0012-no-accounts-single-local-owner.md)). A hosted preview for looking at the
UI runs on Cloudflare Pages, Render and Neon behind Cloudflare Access
([ADR-0016](docs/adr/0016-hosted-preview-pages-render-neon.md), [docs/deploy.md](docs/deploy.md)).

A Workflow starts from a webhook, a schedule, a manual start, or a polling Trigger. A polling
Trigger reads an HTTP endpoint or an IMAP mailbox. The Email Node sends through an `smtp` or
`resend` Credential, through Brevo, or through a configured SMTP server. The integration Nodes
(Slack, Telegram, Discord, AI, Google Sheets) use a Credential for their secret. The setup for each
is in [docs/local.md](docs/local.md). [examples/](examples/README.md) has a GitHub releases to
Discord Workflow that shows a polling Trigger end to end.

## Quickstart

You need Docker, [uv](https://docs.astral.sh/uv/) with Python 3.12, and Node.js 22.

```sh
docker compose up --build
```

Then open http://localhost:8000. You land on the dashboard. Choose "Starter workflows" to create
an example, open it, press "Test workflow", and watch the Run play back on the canvas. The
starters need no credentials, email or network access. Mail sent by Email nodes is caught by a
local mail catcher at http://127.0.0.1:8025. The database is Postgres 17, and it is reset by
`docker compose down -v`.

Run the tests:

```sh
make test          # uv run pytest (unit, integration and fault-injection suites), then npm test
make lint          # ruff, import-linter and the now() lint
make typecheck     # pyright
```

- `make test` needs Docker, because the Python suite starts its own Postgres 17 with testcontainers.
  Run `cd frontend && npm ci` once before `make test`, so the frontend tests have their packages.
- The fault-injection suite (`tests/faults`) runs real worker processes that are killed at
  failpoints. It is part of `make test`.
- `make load` runs the queue and webhook-intake measurements (about 3 minutes). It is
  not part of `make test`. Its results are in [docs/design.md](docs/design.md), section 9.
- `npm run e2e` in `frontend/` runs the Playwright flows (create a Workflow, add nodes, run a Test Run, send email to the catcher) against a running app on
  http://localhost:8000. Set `SMOKE_BASE_URL` for another origin. Set `PLAYWRIGHT_CHROMIUM_PATH` to
  use an installed Chromium instead of the Playwright one. CI runs it after `docker compose up --build`.
- To see traces and dashboards, start the opt-in observability profile:
  `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318 docker compose --profile observability up --build`.
  The setup is in [docs/local.md](docs/local.md).

## Documentation

- [docs/design.md](docs/design.md): the design doc. Section 7 maps each guarantee to its mechanism,
  its gap and the test that proves it.
- [docs/local.md](docs/local.md): settings, email, the integration Credentials (Google, IMAP, AI), observability and rotating the encryption key.
- [docs/deploy.md](docs/deploy.md): the hosted preview on Cloudflare Pages, Render and Neon.
- [docs/adr/](docs/adr/): the architecture decision records, including the trade-offs.
- [GLOSSARY.md](GLOSSARY.md): the vocabulary (Workflow, Version, Run, Step, Attempt, and so on).

## License

No license is granted. The repository has no LICENSE file, so all rights are reserved. The only
permission given is to clone the repository and run it locally. You may not use,
modify, distribute or deploy it, or run it as a service, without the author's written permission.
