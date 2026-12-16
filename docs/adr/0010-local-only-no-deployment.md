# AutoWorkflows runs locally only; there is no deployment

AutoWorkflows runs on one machine, started with `docker compose up` (Postgres 17 and the app) or with the app run from the checkout against that Postgres. It is not deployed anywhere, and nothing in the repository supports a deployment: there is no production compose file, reverse proxy, platform config or deploy guide. This replaces the earlier plan of a free hosted public demo, which is why several parts of the design were shaped by hosting (listed below).

## Consequences

- **One configuration surface: local.** `.env.example` and `docker-compose.yml` hold working development defaults, so `docker compose up` and `make test` need no setup. [docs/local.md](../local.md) describes the settings.
- **The limits are kept as they are.** The quotas, rate limits, retention and the space guard still apply, with env-var overrides for tuning. None can be set to unlimited (`infra/settings.py`).
- **Email.** Sent through Brevo's HTTPS API when `BREVO_API_KEY` is set. Otherwise it is written to the log (the console sender), which is the normal local case.
- **The SSRF guard always uses the strict policy** (ports 80/443, no allowlist). It takes a policy object only so that test fixtures can allow the local scripted HTTP server.
- **No backups.** The database lives in the `pgdata` Docker volume; `docker compose down -v` resets it. The `SECRET_KEYS` canary check at startup stays.
- **`AW_ROLE` stays.** The local app runs `all`; the fault-injection and load suites start separate `worker` processes.

## Decisions that came from the hosted plan

These were taken because the project was to run as a public, multi-tenant demo on free hosting (first Railway's free plan, then an Oracle Cloud Always Free VM). They remain in the code. Each is a candidate to revisit now that the project runs locally; none has been changed by this decision.

| Decision | Why it was taken for hosting | Where |
|---|---|---|
| Postgres is the queue, with no broker | Partly to need only one free database (the other reasons, the atomic enqueue and no outbox, still hold) | [ADR-0001](0001-postgres-is-the-queue.md) |
| No scheduler singleton | Free Postgres hosts put transaction-mode poolers in front, which break session advisory locks | [ADR-0004](0004-no-scheduler-singleton.md) |
| The SPA is served by the API on the same origin | Free frontend and API hosts sit on different registrable domains, which breaks the `SameSite=Lax` cookie | [ADR-0006](0006-spa-served-same-origin.md) |
| One process (`AW_ROLE=all`) runs the API, worker and scheduler | One free service instead of three | design doc 2.1 |
| Memory budget: about 500 MB for app plus Postgres, the RSS watchdog (`RSS_WARN_MB`), and Postgres run with `max_connections=20`, `shared_buffers=64MB`, `work_mem=2MB` | The free plan's RAM | `infra/memory.py`, `docker-compose.yml` |
| Connection pools of 5 per engine, worker concurrency 4, expression pool of 4 | To fit the 20-connection Postgres | `infra/db.py`, design doc 2.1 |
| `DB_STORAGE_BUDGET` of 500 MB, 7-day retention and the 70% / 90% space guard | The free database's storage cap | `infra/storage.py`, design doc 8.8 |
| Multi-tenancy: Workspaces, RLS with two roles, tenant guard tests | Strangers sharing one public instance | [ADR-0005](0005-rls-two-roles.md), design doc 8.1 |
| Sign-up with email verification, login throttling, password reset, Guest Workspaces ("Try the demo") with 24-hour cleanup | Letting the public in without an account, and keeping abuse out | design doc 8.2, 8.3 |
| Per-Workspace quotas, outbound rate limits, the platform email budget and fair scheduling | A public instance that sends HTTP and email will be abused, and one tenant must not starve the rest | design doc 8.7, section 9 |
| Email only through Brevo's HTTPS API, and only to the owner's verified address | The host blocked SMTP; abuse | `engine/email.py` |
| The strict SSRF policy, with no allowlist setting | Outbound HTTP from a public server | design doc 8.6 |
| SSE streams closed by the server every 4 minutes | The host cut idle streams at 5 minutes and every stream at 15 | `sse_max_stream_s` in `infra/settings.py` |
| uvicorn trusts `X-Forwarded-For` from any peer (`--forwarded-allow-ips='*'` in the Dockerfile) | The app sat behind the host's proxy (Caddy) and was never reachable directly. Locally the app port is published, so any client that can reach it can set the address that login throttling counts | `Dockerfile`, `api/routes/auth.py` |
| A 25-second graceful-shutdown drain | Safe redeploys on a host with a stop timeout | `SHUTDOWN_GRACE_S`, design doc 6.8 |
| Key rotation without downtime, and the note about rolling deploys | Rotating the keyring on a running service | design doc 8.4, [docs/local.md](../local.md) |
| `PUBLIC_BASE_URL` builds webhook, Wait, email and error-workflow links | The links had to carry the public HTTPS origin | `infra/settings.py` |

## Licensing

The repository has **no license**, so all rights are reserved. The README grants exactly one thing: cloning and running it locally.
