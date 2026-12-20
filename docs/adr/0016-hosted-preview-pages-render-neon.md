# A hosted preview on Cloudflare Pages, Render and Neon, behind Cloudflare Access

Supersedes the "no deployment" part of [ADR-0010](0010-local-only-no-deployment.md). Running locally with `docker compose up` stays the main way to use the app, and every local default in ADR-0010 is unchanged.

The app can also run as a hosted preview, so its UI can be looked at from a browser without cloning it. The preview is for looking at the UI and UX, not for real work: nothing in it is backed up and the free plans sleep. The layout uses three free plans and no custom domain:

- **Cloudflare Pages** serves the built SPA at `<project>.pages.dev`. Pages Functions in `frontend/functions/api` and `frontend/functions/hooks` forward every `/api` and `/hooks` request to Render (`frontend/edge/proxy.ts`), adding a shared secret in the `X-AW-Proxy-Secret` header. The browser stays on one origin, so [ADR-0006](0006-spa-served-same-origin.md) still holds as the browser sees it: no CORS, no API base URL in the frontend, and the live Run stream passes through the Function.
- **Render** runs the root `Dockerfile` as one free web service (`render.yaml`), `AW_ROLE=all`, so the worker and the scheduler run in the same process as the API.
- **Neon** holds the database. The app uses Neon's direct endpoint, not the pooler, because the worker and the live Run view hold `LISTEN` connections, which PgBouncer in transaction mode breaks.

## Protection

The app has no login of its own ([ADR-0012](0012-no-accounts-single-local-owner.md)). On a public address that would let anyone store Credentials and send HTTP requests from the server, so:

- **Cloudflare Access** (Zero Trust, free) guards the Pages address. `/hooks/*` bypasses Access, because webhook intake and Wait resume URLs are called by other services and carry their own token.
- **The proxy secret** closes the Render service's own `*.onrender.com` address, which Access does not cover. With `AW_PROXY_SECRET` set, every request except `/hooks/` and `GET /api/v1/health` (Render's health check) must carry the secret (`api/proxy_gate.py`). Unset, the check is not installed, so local use is unchanged.
- `HTTP_STRICT_NETWORK=true` is set on the service, so the HTTP Node cannot reach private networks.
- The public development keyring is refused at startup when `AW_PROXY_SECRET` is set.
- **Each person has their own Workspace** ([ADR-0017](0017-hosted-preview-one-workspace-per-access-email.md)). With `AW_ACCESS_TEAM_DOMAIN` and `AW_ACCESS_AUD` set, the API checks the signed token Access adds to each request and gives each email its own Workspace. Before that, everyone Access let in shared the one local Workspace.

## Consequences

- **Migration 0002 runs without superuser rights.** Neon's owner role has `CREATEROLE`, `CREATEDB` and `BYPASSRLS` but is not a superuser, and Postgres 16+ refuses any `ALTER ROLE` that names `SUPERUSER` unless the current user is one. The migration now names only the role attributes that differ from what it wants. Fresh roles have them all off, so on Neon it sets only `LOGIN`, the password and `BYPASSRLS` for `aw_engine`.
- **A provider's database URL is accepted as given.** `postgres://...?sslmode=require&channel_binding=require` is turned into the asyncpg form (`ssl=require`, `channel_binding` dropped), and the dedicated `LISTEN` connections take the `ssl` parameter too.
- **Free-plan behaviour.** Render's free service sleeps after about 15 minutes without traffic, so the first request after that waits for it to wake, and schedules and polling Triggers do not run while it sleeps. While it runs, the worker queries the database every few seconds, so Neon's compute stays awake. When the service sleeps, Neon suspends too.
- **Three dashboards hold the configuration.** No secret is committed: `render.yaml` marks them `sync: false` or `generateValue`, and the Pages project holds its own two values. [docs/deploy.md](../deploy.md) has the steps.

## Considered

- **A custom domain proxied through Cloudflare to Render.** This is simpler (no Function, Access on the domain), but the account has no domain.
- **The browser calling Render directly with CORS**, as a split frontend usually does. Access on Pages would not cover the API, so the app would need its own login, which ADR-0012 removed.
