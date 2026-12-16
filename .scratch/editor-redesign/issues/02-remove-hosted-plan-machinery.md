# 02: Remove the hosted-plan machinery

**What to build:** The engine and nodes stop acting like a shared free host. Nothing limits a Workspace except the machine, email goes over SMTP to anyone, the HTTP node can call local services, and long-lived streams stay open. The compose setup gains a local mail catcher.

**Blocked by:** None (can start immediately)

**Status:** ready-for-agent

**Wave:** 1 (runs in parallel with 01 and 03; may still be running while wave 2 starts)

Read `ticket-rules.md` and `spec.md` first.

## Write set

- **Owns:** `src/autoworkflows/engine/` (except the guest cleanup line in retention, which ticket 01 removes), `src/autoworkflows/nodes/`, `src/autoworkflows/domain/` (quotas, storage, credentials kinds), `src/autoworkflows/infra/` except `auth.py`, `audit.py` and `tenancy.py`, `src/autoworkflows/migrations/versions/` (new revisions from `0037_*`), `observability/`, `tests/engine/`, `tests/nodes/`, `tests/domain/`, `tests/infra/`, `tests/faults/`, `tests/load/`, `tests/test_quotas.py`, `tests/test_quota_settings.py`, `tests/test_memory.py`.
- **Shared files** (edit only your lines): `src/autoworkflows/infra/settings.py` (remove quota, memory, storage and email-budget settings; add the strict-network and SMTP settings), `src/autoworkflows/infra/schema.py` (remove the quota and budget tables), `src/autoworkflows/api/routes/*.py` (**only** delete calls into the removed quota and storage-guard code; do not add routes), `docker-compose.yml` (Postgres settings, add the mail catcher; ticket 01 edits the port mapping), `.env.example`.
- **Must not touch:** `frontend/`, identity code under `src/autoworkflows/api/` (`context`, `guest`, the auth and api-key routes), `tests/auth/`.

## Seams

- Ticket 01 owns migration `0036`. Yours start at `0037`. If ticket 01 has not merged, number from `0037` anyway and leave the chain pointing at `0036`; the main agent resolves the join at merge.
- The `smtp` Credential kind is registered in the domain's kind registry (its fields: host, port, username, password, security mode). Ticket 01's kinds endpoint and ticket 05's Credentials page read that registry. Do not edit the API for it.

## Acceptance criteria

- [ ] Per-Workspace quotas, fair scheduling, the platform email budget, the process-memory watchdog, the storage budget and the space guard are gone (code, tables through a forward migration, settings, tests, dashboard panels that reference them). None can fail a request or a Step any more.
- [ ] Retention is a setting. Its default is 30 days. A test advances the database clock and checks that pruning follows the setting.
- [ ] Worker concurrency, connection pools and the Postgres settings in compose return to ordinary defaults (about 16 concurrent Steps). One `all` process still starts and passes the fault-injection suite.
- [ ] Outbound rate limits remain only for Discord and for HTTP requests where the Node asks for a limit.
- [ ] SSE streams are no longer closed by the server on a timer. A test holds a stream open past the old limit using the database clock.
- [ ] The Email node sends over SMTP to any recipient, using an `smtp` Credential. The Brevo path still works when `BREVO_API_KEY` is set. With no Credential and no key, email is written to the log as today.
- [ ] `docker-compose.yml` has a local mail catcher service with its web page on `127.0.0.1`, and the app can reach it by service name.
- [ ] The HTTP node's SSRF policy defaults to permissive: `localhost`, private addresses and any port are allowed. A setting turns on the strict policy (ports 80/443 only, no private addresses), and a test proves both modes through a Workflow Run.
- [ ] The Postgres queue, the lease and recovery behaviour, graceful shutdown, `SECRET_KEYS` with key rotation and `AW_ROLE` behave exactly as before. Their tests pass untouched.
- [ ] All backend checks in `ticket-rules.md` pass.

## Hand-off

In your report, list every setting you removed, added or changed a default for, with old and new values. The main agent needs it for `docs/local.md`.
