# The hosted preview: Cloudflare Pages, Render and Neon

The app normally runs locally ([docs/local.md](local.md)). It can also run as a hosted preview for looking at the UI, on three free plans ([ADR-0016](adr/0016-hosted-preview-pages-render-neon.md)):

- **Neon** holds Postgres.
- **Render** runs the API, worker and scheduler from the root `Dockerfile`, through the `render.yaml` Blueprint.
- **Cloudflare Pages** serves the SPA and forwards `/api` and `/hooks` to Render with a shared secret. **Cloudflare Access** decides who may open it.

Pushes to `main` deploy Render and Pages automatically. No secret lives in the repository. Do the steps in order, because each one needs a value from the one before.

## 1. Neon

1. Create a project (Postgres 17 or later).
2. Copy the **direct** connection string, not the pooled one: its host has no `-pooler`. Paste it as Neon gives it, for example `postgresql://neondb_owner:...@ep-xxx.region.aws.neon.tech/neondb?sslmode=require&channel_binding=require`. The app converts `sslmode` for its driver.

The first deploy's migrations create the `aw_api` and `aw_engine` roles. Neon's owner role may do that without being a superuser.

## 2. Render

1. New > Blueprint > pick this repository. It creates the `autoworkflows` web service (free plan, Docker, health check `/api/v1/health`). Render generates `AW_API_DB_PASSWORD`, `AW_ENGINE_DB_PASSWORD` and `AW_PROXY_SECRET`.
2. Enter the values marked `sync: false`:
   - `DATABASE_URL`: the Neon string from step 1.
   - `SECRET_KEYS`: a new keyring, `v1:` followed by 32 random bytes in base64. Make one with `python -c "import os,base64;print('v1:'+base64.b64encode(os.urandom(32)).decode())"`. Keep a copy: losing it makes stored Credentials unreadable. The public development key is refused.
   - `AW_ALLOWED_HOSTS`: the service's own host name from the top of its page, for example `autoworkflows.onrender.com` (no `https://`).
   - `PUBLIC_BASE_URL`: the Pages address from step 3, for example `https://autoworkflows.pages.dev`. Put a placeholder until then and change it after step 3.
3. Wait for the deploy. `https://<service>.onrender.com/api/v1/health` should answer `{"status":"ok",...}`. Every other path there answers 403, which is intended: the app is reached through Pages.

## 3. Cloudflare Pages

1. Workers & Pages > Create > Pages > connect this repository:
   - Framework preset: None
   - Root directory: `frontend`
   - Build command: `npm ci && npm run build`
   - Build output directory: `dist`
   - Environment variable `NODE_VERSION`: `22`
2. In the project's Settings > Variables and Secrets (production), add:
   - `AW_API_ORIGIN`: the Render URL, for example `https://autoworkflows.onrender.com`.
   - `AW_PROXY_SECRET` (type Secret): copy the value Render generated.
3. Redeploy so the Function sees them. With no `404.html`, Pages serves `index.html` for any path, so deep links open the SPA.
4. Set `PUBLIC_BASE_URL` on Render to the Pages address if you used a placeholder.

## 4. Cloudflare Access

1. Zero Trust > Access > Applications > Add > Self-hosted. Application domain: the Pages address (`<project>.pages.dev`). Policy: Allow, with your email (and anyone else who should see the preview). The free plan covers up to 50 users.
2. Add a second application for `<project>.pages.dev/hooks/*` with a **Bypass** policy for Everyone, so webhooks and Wait resume links still reach the app. Skip it if the preview never receives webhooks.

Open the Pages address. Access asks for your email, then the dashboard loads.

## What to expect

- **The free Render service sleeps after about 15 minutes without traffic.** The next request takes tens of seconds while it wakes. Schedules and polling Triggers do not run while it sleeps.
- **Neon stays awake while the service runs**, because the worker checks the queue every few seconds. It suspends when the service sleeps.
- **The HTTP Node and polling Triggers may reach only public addresses on ports 80 and 443** (`HTTP_STRICT_NETWORK=true`).
- **There are no backups.** Treat the data as disposable.
- **Email:** with no Credential on an Email Node, mail goes to the log, because there is no mail catcher. Use an `smtp` or `resend` Credential to send real mail.
