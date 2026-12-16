# 01: Local mode backend and the new API

**What to build:** Opening the app needs no account. The API treats every request as one local owner in one hidden Workspace, only a local browser origin can drive `/api` and the SPA, and the new endpoints the redesigned UI needs exist. After this ticket the frontend is regenerated against a stable API.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

**Wave:** 1 (runs in parallel with 02 and 03)

Read `ticket-rules.md` and `spec.md` first.

## Write set

- **Owns:** `src/autoworkflows/api/`, `src/autoworkflows/migrations/versions/` (new revision `0036_*` only), `src/autoworkflows/infra/auth.py`, `src/autoworkflows/infra/audit.py`, `src/autoworkflows/infra/tenancy.py`, `src/autoworkflows/main.py`, `tests/api/`, `tests/auth/` (deleted), `tests/tenancy/`, `tests/test_migrations.py`, `frontend/openapi.json`, `frontend/src/api/schema.d.ts`, `scripts/export_openapi.py`.
- **Shared files** (edit only your lines): `src/autoworkflows/infra/settings.py` (remove identity and guest settings, add the Host allowlist setting), `src/autoworkflows/infra/schema.py` (remove identity tables), `src/autoworkflows/engine/retention.py` (remove only the guest cleanup), `tests/conftest.py` (fixtures for the fixed local owner), `docker-compose.yml` (bind the app port to `127.0.0.1` only), `Dockerfile` (remove forwarded-ip trust).
- **Must not touch:** `frontend/src/` except the generated schema file, `src/autoworkflows/engine/` except the one line above, `src/autoworkflows/nodes/`.

## Seams

- Keep the request-context dependency names (`RequestContextDep`, `EditorContextDep`, `OwnerContextDep`). They now resolve to the fixed local owner, so route modules need no edits for identity.
- New routes go in **new route modules** wherever possible, so ticket 02's edits to existing routes (quota calls) do not collide.
- Migration `0036` is yours. Ticket 02 starts at `0037`. Update the head assertion in `tests/test_migrations.py` to `0036` only. Ticket 02 will move it forward when they merge.
- You regenerate the OpenAPI document and `schema.d.ts` **once, at the end**. Tickets 04 to 07 consume them.

## Acceptance criteria

- [ ] A fresh start creates one Workspace and one local owner. Every `/api` request works with no cookie, key or header other than the request-header the existing CSRF check requires for writes.
- [ ] Sign-up, login, logout, verification, password reset, login throttling, the Guest Workspace demo and its cleanup, sessions, one-time email tokens and API keys are gone (routes, code, tables through a forward migration `0036`, tests). Old migrations are not edited.
- [ ] Audit rows and Approval decisions record "local" as the actor. No code path needs a user id.
- [ ] Row-level security, composite foreign keys, the two database roles and the tenant-guard tests still pass.
- [ ] `/api` and the SPA reject a request whose Host header is not in the allowlist (`localhost`, `127.0.0.1`, `[::1]`, plus a setting). `/hooks/<token>` and Wait resume URLs are exempt. A test proves each case through the HTTP API.
- [ ] Writes without the custom request header are refused, and the API sends no CORS headers.
- [ ] `docker-compose.yml` publishes the app on `127.0.0.1` only. The proxy-trust flag is removed from the image.
- [ ] `GET` overview of Workflows returns, per Workflow, its Trigger kinds, the last Run's status and time, and a 7-day success rate, plus a stats summary (Runs today, failed Runs today, pending Approvals).
- [ ] Workflow export returns a versioned JSON document with the Draft only. It contains no Credentials, no Trigger tokens and no ids that tie it to this database. Import creates a new Workflow from such a document, refuses an unknown format version with a clear error, and refuses a document that references a Credential or Body Workflow that does not exist by reporting it as a problem to fix rather than failing silently.
- [ ] Duplicate Workflow creates a copy of the Draft with a new name and no Triggers.
- [ ] A Starter workflows list returns the existing sample Workflows, and creating one from a starter makes a new Workflow. It does not depend on the removed guest code.
- [ ] A Credential kinds endpoint returns each kind and its fields (name, label, whether secret, required), read from the domain's kind registry, so a kind added there appears without an API change.
- [ ] A system endpoint returns the app version and a health summary for the About box.
- [ ] `frontend/openapi.json` and `schema.d.ts` are regenerated, and `tests/test_openapi_fresh.py` passes.
- [ ] All backend checks in `ticket-rules.md` pass.

## Hand-off

In your report, list every API route you added or removed, with its path, so tickets 04 to 07 and the main agent can use it.
