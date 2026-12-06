# 02: Railway deploy and memory budget

**What to build:** The single image is deployed to Railway's free plan with `AW_ROLE=all`, alongside a Railway Postgres tuned for the memory budget. Idle and loaded RSS are measured and written down, so the runtime numbers in the spec are confirmed or corrected. The Render + Aiven fallback is documented.

**Blocked by:** 01 (Dev skeleton and CI)

**Status:** ready-for-human

- [ ] The app is reachable on its `*.up.railway.app` domain, with the health endpoint green
- [ ] Postgres runs with `max_connections=20`, `shared_buffers=64MB`, `work_mem=2MB`
- [x] The app warns in its logs when RSS exceeds 250 MB
- [ ] Measured idle and loaded RSS for the app and Postgres are recorded in the design doc's measured-limits section
- [x] The deploy steps and the Render + Aiven fallback are documented

## Comments

- Partially implemented: RSS watchdog, compose Postgres tuning, railway.json, `docs/deploy.md`, design-doc skeleton with local measurements (app idle ≈87 MB, Postgres ≈28–36 MiB).
- **Held for human:** needs a Railway account to deploy, apply `ALTER SYSTEM` tuning, and measure RSS on Railway; also verify Aiven `avnadmin` can create BYPASSRLS roles. Status stays `ready-for-human` until then.
