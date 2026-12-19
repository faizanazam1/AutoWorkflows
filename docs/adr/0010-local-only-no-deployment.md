# AutoWorkflows runs locally only; there is no deployment

> The "no deployment" part is superseded by [ADR-0016](0016-hosted-preview-pages-render-neon.md), which adds a hosted preview on Cloudflare Pages, Render and Neon. Local use and every default below are unchanged.

AutoWorkflows runs on one machine, started with `docker compose up` (Postgres 17 and the app) or with the app run from the checkout against that Postgres. It is not deployed anywhere, and nothing in the repository supports a deployment: there is no production compose file, reverse proxy, platform config or deploy guide. This replaces the earlier plan of a free hosted public demo. Several parts of the design were shaped by that plan; the table below records what happened to each.

## Consequences

- **One configuration surface: local.** `.env.example` and `docker-compose.yml` hold working development defaults, so `docker compose up` and `make test` need no setup. [docs/local.md](../local.md) describes the settings.
- **Email.** The Email node sends over SMTP or Resend to any recipient, using an `smtp` or `resend` Credential. Brevo's HTTPS API is used when `BREVO_API_KEY` is set. With none of these, email is written to the log. The compose file runs a local mail catcher so messages can be read.
- **The SSRF guard is permissive by default** (localhost, private addresses, any port). `HTTP_STRICT_NETWORK` turns the strict policy (ports 80/443, no private addresses) back on.
- **No backups.** The database lives in the `pgdata` Docker volume; `docker compose down -v` resets it. The `SECRET_KEYS` canary check at startup stays.
- **`AW_ROLE` stays.** The local app runs `all`; the fault-injection and load suites start separate `worker` processes.

## Decisions that came from the hosted plan

These were taken because the project was to run as a public, multi-tenant demo on free hosting (first Railway's free plan, then an Oracle Cloud Always Free VM). The editor redesign revisited each one. Status: **removed**, **kept** (with the local reason) or **changed**.

| Decision | Status | Where |
|---|---|---|
| Postgres is the queue, with no broker | **Kept.** The atomic enqueue and no outbox still hold | [ADR-0001](0001-postgres-is-the-queue.md) |
| No scheduler singleton | **Kept.** It works and is tested; advisory locks would add nothing | [ADR-0004](0004-no-scheduler-singleton.md) |
| The SPA is served by the API on the same origin | **Kept.** No CORS and one image; the dev server proxies `/api` | [ADR-0006](0006-spa-served-same-origin.md) |
| One process (`AW_ROLE=all`) | **Kept** | design doc 2.1 |
| Memory budget, the RSS watchdog, Postgres `max_connections=20` | **Removed.** Postgres runs with its defaults | `docker-compose.yml` |
| Connection pools of 5, worker concurrency 4, expression pool of 4 | **Changed.** Pools 10/10, worker concurrency 16 (`WORKER_CONCURRENCY`), the expression pool uses the Python default | `infra/db.py`, `infra/settings.py` |
| `DB_STORAGE_BUDGET`, the 70% / 90% space guard, 7-day retention | **Removed / changed.** The guard and the budget are gone. Retention stays, as `RETENTION_DAYS`, default 30 | `engine/retention.py` |
| Multi-tenancy: Workspaces, RLS with two roles, tenant guard tests | **Kept, hidden.** One Workspace exists and the UI never shows it | [ADR-0005](0005-rls-two-roles.md), [ADR-0012](0012-no-accounts-single-local-owner.md) |
| Sign-up, email verification, login throttling, password reset, Guest Workspaces, sessions, API keys, roles | **Removed** | [ADR-0012](0012-no-accounts-single-local-owner.md) |
| Per-Workspace quotas, outbound rate limits, the platform email budget, fair scheduling | **Removed.** Outbound rate limits remain only for Slack (60 a minute per Workspace), Telegram (30 a minute per Workspace), Discord (20 a minute per Workspace), AI (50 a minute per Credential), Google Sheets (60 a minute per Credential) and an HTTP node that sets `rate_limit_per_min` | design doc 8.6 |
| Email only through Brevo, only to the owner's verified address | **Changed.** SMTP, Resend or Brevo, any recipient | `engine/email.py` |
| The strict SSRF policy with no setting | **Changed.** Permissive by default; `HTTP_STRICT_NETWORK` opts in to strict | design doc 8.6 |
| SSE streams closed by the server every 4 minutes, and 5 per Workspace | **Removed** | `api/run_stream.py` |
| uvicorn trusts `X-Forwarded-For` from any peer | **Removed.** The port binds to `127.0.0.1`, and a Host allowlist guards `/api` and the SPA | `Dockerfile`, `docker-compose.yml`, [ADR-0012](0012-no-accounts-single-local-owner.md) |
| A 25-second graceful-shutdown drain | **Kept** | `SHUTDOWN_GRACE_S`, design doc 6.8 |
| Key rotation without downtime | **Kept** | design doc 8.4, [docs/local.md](../local.md) |
| `PUBLIC_BASE_URL` builds webhook, Wait and error-workflow links | **Kept** | `infra/settings.py` |

## Licensing

The repository has **no license**, so all rights are reserved. The README grants exactly one thing: cloning and running it locally.
