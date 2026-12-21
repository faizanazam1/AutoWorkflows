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
3. Check the two Cloudflare Access values the Blueprint sets ([ADR-0017](adr/0017-hosted-preview-one-workspace-per-access-email.md)). They are not secrets, and `render.yaml` holds this project's values. For another Access team or application, change them there, or on the service's Environment page:
   - `AW_ACCESS_TEAM_DOMAIN`: the team's domain, for example `rough-hat-a110.cloudflareaccess.com` (the team domain is shown in the Zero Trust settings).
   - `AW_ACCESS_AUD`: the Access application's AUD tag, from step 4 (the Application Audience (AUD) Tag on the Pages application's page in Zero Trust > Access > Applications).

   With both set, the API refuses any request without a valid Access token (except `/hooks/` and the health check) and gives each signed-in email its own Workspace. They need `AW_PROXY_SECRET`, which the Blueprint generates; without it the service refuses to start. If the service was created before these were in `render.yaml` and the Blueprint does not sync them, add both by hand on the service's Environment page.
4. Wait for the deploy. `https://<service>.onrender.com/api/v1/health` should answer `{"status":"ok",...}`. Every other path there answers 403, which is intended: the app is reached through Pages.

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

1. Zero Trust > Access > Applications > Add > Self-hosted. Application domain: the Pages address (`<project>.pages.dev`). Policy: Allow, with your email (and anyone else who should see the preview). Its AUD tag is the `AW_ACCESS_AUD` value on Render (step 2).
2. Add a second application for `<project>.pages.dev/hooks/*` with a **Bypass** policy for Everyone, so webhooks and Wait resume links still reach the app. Skip it if the preview never receives webhooks.
3. Optional, for a branded login page: add a third application for `<project>.pages.dev/brand/*` with a **Bypass** policy for Everyone, so the login page can show `frontend/public/brand/logo.svg` before sign-in. Then, in Zero Trust > Settings > Custom Pages > Login page, set the logo to `https://<project>.pages.dev/brand/logo.svg`, the background to `#17181c`, the text color to `#e7e8eb` and the organization name to `AutoWorkflows`, to match the app.

Open the Pages address. Access asks for your email, then the dashboard loads in your own, empty Workspace.

### Letting more people in

Each person Access lets in gets their own Workspace on their first visit, and sees only their own Workflows, Runs and Credentials. To let more people in, change the Pages application's Allow policy by hand (Zero Trust > Access > Applications > the Pages application > Policies): add their emails, or an email domain (`Emails ending in`), or for a fully open preview, `Everyone` with the One-time PIN login method, which lets in anyone who can receive mail. Cloudflare's free Zero Trust plan has 50 seats; each person who signs in takes one, and Access refuses new sign-ins past that until you remove users in Zero Trust to free seats. Keep the `/hooks/*` Bypass application as it is.

Rows created before per-user Workspaces existed stay in the hidden local Workspace, where no signed-in person sees them.

## What to expect

- **The free Render service sleeps after about 15 minutes without traffic.** The next request takes tens of seconds while it wakes. Schedules and polling Triggers do not run while it sleeps.
- **Neon stays awake while the service runs**, because the worker checks the queue every few seconds. It suspends when the service sleeps.
- **The HTTP Node and polling Triggers may reach only public addresses on ports 80 and 443** (`HTTP_STRICT_NETWORK=true`).
- **There are no backups.** Treat the data as disposable.
- **Each Workspace has quotas** ([ADR-0018](adr/0018-hosted-preview-per-workspace-quotas.md)), set in `render.yaml`: 60 Runs an hour, 120 Steps a minute, 25 Workflows, 10 Credentials, and schedules or polling no more often than every 5 minutes. Finished Runs are kept 7 days.
- **Cap the Neon project** (Neon console > the project > Settings > Usage limits, or the API's `settings.quota`) so a runaway Workspace cannot use the whole free allowance: 768 MB of logical size, 20 GB written and 4 GB of data transfer a month. Render's free instance hours cannot be capped; they are shared by every free service on the account, so watch them in the Render billing page.
- **Email:** with no Credential on an Email Node, mail goes to the log, because there is no mail catcher. Use an `smtp` or `resend` Credential to send real mail.
