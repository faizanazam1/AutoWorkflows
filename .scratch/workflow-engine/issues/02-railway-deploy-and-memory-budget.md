# 02: Deploy the hosted demo and measure the memory budget

**What to build:** The single image is deployed with `AW_ROLE=all` on one Oracle Cloud Always Free VM, with Postgres 17 tuned for the memory budget and Caddy for HTTPS (`deploy/compose.prod.yml`, ADR-0011). Idle and loaded RSS are measured and written down, so the runtime numbers in the spec are confirmed or corrected. Railway (Hobby, paid) is documented as the alternative.

**Blocked by:** 01 (Dev skeleton and CI)

**Status:** ready-for-human

- [ ] The app is reachable over HTTPS on its domain (a `sslip.io` name for the VM's IP is fine), with the health endpoint green
- [x] Postgres runs with `max_connections=20`, `shared_buffers=64MB`, `work_mem=2MB` (set on its command line in `deploy/compose.prod.yml`)
- [x] The app warns in its logs when RSS exceeds 250 MB
- [ ] Measured idle and loaded RSS for the app and Postgres are recorded in the design doc's measured-limits section
- [x] The deploy steps and the Railway alternative are documented

## Comments

- Partially implemented: RSS watchdog, compose Postgres tuning, railway.json, `docs/deploy.md`, design-doc skeleton with local measurements (app idle ≈87 MB, Postgres ≈28–36 MiB).
- **Held for human:** needs a Railway account to deploy, apply `ALTER SYSTEM` tuning, and measure RSS on Railway; also verify Aiven `avnadmin` can create BYPASSRLS roles. Status stays `ready-for-human` until then.
- Lead (2026-12-06): Railway's free plan changed to a one-time $5 trial, then $1 a month with services sleeping when idle. The engine never idles, so it cannot fit (ADR-0011). The host is now an Oracle Cloud Always Free VM; `deploy/compose.prod.yml`, `deploy/Caddyfile` and `deploy/.env.prod.example` are ready, and CI starts the production stack with `DOMAIN=localhost` on every push. The Render + Aiven fallback was dropped.
- **Held for human:** create the Oracle account and VM, open ports 80/443, and add an SSH key (docs/deploy.md, "Oracle Cloud Always Free VM", step 1). An agent can do steps 2 to 6 over SSH, then the measurements.

