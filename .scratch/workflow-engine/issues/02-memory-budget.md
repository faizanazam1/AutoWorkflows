# 02: Measure the memory budget

**What to build:** Postgres is tuned for the memory budget, the app warns when its RSS is over budget, and idle and loaded RSS are measured and written down, so the runtime numbers in the spec are confirmed or corrected. The budget itself comes from the free host first planned for the demo **[hosted plan]** (ADR-0010).

**Blocked by:** 01 (Dev skeleton and CI)

**Status:** resolved

- [x] Postgres runs with `max_connections=20`, `shared_buffers=64MB`, `work_mem=2MB` (set on its command line in `docker-compose.yml`)
- [x] The app warns in its logs when RSS exceeds 250 MB
- [x] Measured idle and loaded RSS for the app and Postgres are recorded in the design doc's measured-limits section (local)

## Comments

- Implemented: RSS watchdog, compose Postgres tuning, design-doc section 9 with local measurements (app idle ≈87 MB, Postgres ≈28–36 MiB).
- 2026-12-17: the project runs locally only (ADR-0010). The hosted deployment and its measurements were dropped. Everything left in this ticket is done.
