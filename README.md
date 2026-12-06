# AutoWorkflows

A hosted, multi-tenant workflow engine with a visual editor. Workflows are graphs of Nodes (HTTP,
Transform, Condition, Delay, Wait, Approval, Loop, Sub-workflow, Email, Discord). Each Run is
durable: its Steps are queued in Postgres, retried with backoff, and recovered after a crash, and
every Step's status and output is recorded in an append-only event log that the UI streams live.

- **Live demo:** the link will be added after deployment.
- **Hosted demo only.** The project is deployed by its author on free tiers. Self-hosting is not
  supported ([ADR-0010](docs/adr/0010-hosted-only-no-self-hosting.md)). Running it locally is for
  evaluation.

## Quickstart (local)

You need Docker, [uv](https://docs.astral.sh/uv/) with Python 3.12, and Node.js 22.

```sh
docker compose up --build
```

Then open http://localhost:8000 and choose "Try the demo". You get a Guest Workspace with sample
Workflows. Open one, press "Test run", and follow the Run's timeline. The samples need no
credentials, email or network access. The database is Postgres 17, and it is reset by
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
- `make load` runs the queue, webhook-intake and noisy-tenant measurements (about 3 minutes). It is
  not part of `make test`. Its results are in [docs/design.md](docs/design.md), section 9.
- `npm run e2e` in `frontend/` runs the Playwright smoke test against a running app on
  http://localhost:8000. Set `SMOKE_BASE_URL` for another origin. Set `PLAYWRIGHT_CHROMIUM_PATH` to
  use an installed Chromium instead of the Playwright one. CI runs it after `docker compose up --build`.
- To see traces and dashboards, start the opt-in observability profile:
  `OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318 docker compose --profile observability up --build`.
  The setup is in [docs/deploy.md](docs/deploy.md).

## Documentation

- [docs/design.md](docs/design.md): the design doc. Section 7 maps each guarantee to its mechanism,
  its gap and the test that proves it.
- [docs/deploy.md](docs/deploy.md): how the hosted demo is deployed, and how to rotate the
  encryption key.
- [docs/adr/](docs/adr/): the architecture decision records, including the trade-offs.
- [GLOSSARY.md](GLOSSARY.md): the vocabulary (Workflow, Version, Run, Step, Attempt, and so on).

## License

No license is granted. The repository has no LICENSE file, so all rights are reserved. The only
permission given is to clone the repository and run it locally to evaluate it. You may not use,
modify, distribute or deploy it, or run it as a service, without the author's written permission.
