# Builder conventions

Rules every implementation ticket follows. Read this before writing code.

## Layout and imports
- Python package `src/autoworkflows/`: `domain` (pure, no I/O, imports nothing from the project), `engine` (queue, transitions, worker, scheduler; the only user of the `aw_engine` role), `nodes` (one module per Node type; imports only `domain` and the node SDK), `triggers`, `api` (FastAPI; `aw_api` role), `infra` (db, crypto, http, settings, expressions). `main.py` is the composition root.
- `api` and `engine` never import each other (import-linter enforces it). Shared code goes in `domain` (pure) or `infra`.
- Run commands with `uv run ...`. The `UV_NATIVE_TLS` warning is harmless.

## Database
- Tables are SQLAlchemy Core `Table`s in `src/autoworkflows/infra/schema.py` (no ORM).
- Migrations are hand-written Alembic revisions in `src/autoworkflows/migrations/versions/`. **Revision ids must be ≤ 32 characters** (`alembic_version.version_num` is varchar(32)). Use `NNNN_short_name`, chained linearly. Update the head assertion in `tests/test_migrations.py`.
- Ids are UUIDv7 from `autoworkflows.infra.ids.new_id()`, generated in the app; no DB id defaults.
- Time: SQL must use `app_now()`, never `now()` or `CURRENT_TIMESTAMP` (`scripts/lint_no_now.py` rejects them). Never compare against a timestamp computed in Python. Column defaults use `sa.text("app_now()")`.
- **Every tenant table**: `workspace_id uuid NOT NULL`, `UNIQUE (workspace_id, id)`, `migrations.helpers.enable_tenant_rls(table)`, composite FKs `(workspace_id, x_id) REFERENCES x (workspace_id, id)` to other tenant tables, and a row factory registered in `tests/tenancy/registry.py`. Global (non-tenant) tables go in `TENANT_TABLE_ALLOWLIST` with a reason. The catalog guard test fails otherwise.
- Request handlers read/write tenant data only inside `infra.tenancy.tenant_transaction(engine, workspace_id)` on the `aw_api` engine (`request.app.state.engine`). Global tables (users, sessions) use `global_transaction`.

## API
- Routes live under `/api/v1` in `src/autoworkflows/api/routes/<area>.py`, included in `api/app.py`.
- Errors: raise `api.problems.ProblemError(status, code, title, detail=None, **extra)`. All errors are RFC 9457 `application/problem+json` with a `code`. Validation-style errors use `errors=[{node_key?, edge_id?, path, code, message}]`.
- Auth: tenant routes depend on `api.context.RequestContextDep` (or `EditorContextDep` / `OwnerContextDep`). It yields `RequestContext(workspace_id, role, user_id?, api_key_id?)`.
- Lists use cursor pagination (`api.pagination`): `?cursor=<last id>&limit=N`, newest first, response `{"items": [...], "next_cursor": ...}`.
- Mutating requests require the `X-Requested-With` header (CSRF).

## Tests
- Test only through observable behaviour: the HTTP API, webhook/resume endpoints, and DB state through the API. Never call internal helpers like the claim query. Never mock the database. No sleeps: move time with `db.advance_time(...)`.
- Fixtures (`tests/conftest.py`): `db` (fresh cloned DB per test; `db.api_engine`, `db.engine_engine`, `db.owner_engine`, `db.advance_time`), `settings`, `app`, `app_client` (unauthenticated), `workspace_factory.create()`, and `as_workspace(ws_id, role)` → an httpx client authenticated as that Workspace and role (dependency override).
- Before reporting, all must pass: `uv run ruff check .`, `uv run ruff format --check .`, `uv run lint-imports`, `uv run pyright`, `uv run python scripts/lint_no_now.py`, `uv run pytest -q`.
- Do not commit or push. The lead engineer reviews and commits.
