# The demo runs on an Oracle Cloud Always Free VM, not on Railway's free plan

The spec planned the hosted demo on Railway's free plan, assumed to give $5 of usage every month. At deploy time (December 2026) Railway offers a one-time 30-day trial with $5 of credit, then a Free plan with $1 of usage credit a month on which idle services sleep. The engine cannot fit that plan: its scheduler loop queries Postgres every second and its workers hold a LISTEN connection, so neither the app nor the database is ever idle and neither sleeps, and running both around the clock costs more than $1 a month. Making the engine sleep between requests would stop cron, timers, polling, timeouts and guest cleanup while it sleeps, which hollows out what the demo is meant to show.

The demo therefore runs on one Oracle Cloud Always Free VM (an Ampere A1 instance), with the existing image, Postgres 17 and Caddy for HTTPS, started from `deploy/compose.prod.yml`. It costs $0, never sleeps, and has room for the optional observability stack.

## Consequences

- **The operator owns the host.** OS updates, Docker, the firewall and disk space are the author's job, not a platform's. `docs/deploy.md` lists the steps.
- **Deploys are manual:** pull and `docker compose ... up -d --build` on the VM. There is no deploy on push.
- **HTTPS is Caddy's.** It obtains and renews the certificate for `DOMAIN`. A `sslip.io` name for the VM's IP needs no DNS setup.
- **Only Caddy is reachable.** The app trusts `X-Forwarded-For` from any peer (the Dockerfile's uvicorn flags), so the app port is never published; Postgres is reachable only from the app.
- **Still no backups** (ADR-0010). The database lives in a Docker volume on the VM's boot disk.
- **Oracle may reclaim idle Always Free instances.** An instance that stays nearly idle for a week can be stopped. The engine's steady background work may keep it above the threshold, but the guarantee is upgrading the account to Pay As You Go, which keeps Always Free resources free. Check Oracle's current terms at deploy time.
- **Railway stays documented as the paid alternative** (Hobby plan): `railway.json` and its section in `docs/deploy.md` are kept. The Render + Aiven fallback is dropped: Render's free web service also sleeps when idle.
- The memory budget (Postgres tuning, the 250 MB RSS warning) was set for Railway. It is kept: it keeps the demo small, and the measured numbers stay comparable.

This amends ADR-0010, which named Railway as the host. Everything else in ADR-0010 stands.
