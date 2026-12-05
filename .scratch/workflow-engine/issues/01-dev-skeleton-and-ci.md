# 01: Dev skeleton and CI

**What to build:** A developer (or interviewer) clones the repo, runs `docker compose up`, and gets FastAPI, Postgres 17 and Alembic migrations running. A health endpoint responds, and a placeholder React SPA is served by FastAPI on the same origin (ADR-0006). `make test` runs pytest against testcontainers. CI runs the checks on every push. `AW_ROLE` exists, with `all` as the default.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

- [ ] `docker compose up` with no setup brings up the app and Postgres 17, using a `.env.example` of dev defaults
- [ ] `GET /api/v1/health` reports app and database status
- [ ] The built SPA placeholder is served at `/`, and unknown non-API paths fall back to it
- [ ] Alembic runs on startup or with one command; the baseline migration is empty
- [ ] `make test` runs pytest with testcontainers Postgres 17 locally
- [ ] GitHub Actions runs ruff, pyright and pytest on every push
