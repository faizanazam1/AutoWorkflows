# Deploying the hosted demo

AutoWorkflows is deployed by its author on free tiers only. Railway is the primary target. Render web plus Aiven Postgres is the documented fallback. Both run the same image built from the repository's `Dockerfile`. Self-hosting is not supported (ADR-0010).

The image runs `alembic upgrade head` and then uvicorn on `$PORT`, with `AW_ROLE=all`. The health endpoint is `GET /api/v1/health`. It returns 200 with `{"status":"ok","app":"ok","database":"ok"}` and 503 when the database is unreachable.

## Before you start

- Pick two strong random passwords, one for `AW_API_DB_PASSWORD` and one for `AW_ENGINE_DB_PASSWORD`. For example, run `openssl rand -base64 32` twice. The defaults in `Settings` (`aw_api_dev`, `aw_engine_dev`) are for local development only. Never deploy with them.
- Keep the passwords in the platform's variable store. Do not commit them.
- Create the credential keyring: `SECRET_KEYS`, a comma-separated list of `vN:<base64>` entries, each key 32 random bytes. For example, `echo "v1:$(openssl rand -base64 32)"`. The first entry encrypts new credentials, and every entry decrypts. There is no default: the app refuses to start when it is unset. Never reuse the development key from `.env.example`, which is public. The app also refuses to start if the keys cannot decrypt its canary row, and it refuses to start if `SECRET_KEYS` is malformed.
- To rotate a key, add the new key as the first entry and keep the old one after it, so existing credentials still decrypt. Losing every key that encrypted stored credentials makes them unreadable.

## Railway (primary)

### 1. Create the project

1. In Railway, choose **New Project → Deploy from GitHub repo** and select this repository. Railway reads `railway.json`, which selects the Dockerfile builder, the health check at `/api/v1/health` and the `ON_FAILURE` restart policy.
2. Do not deploy yet. Add the database first (step 2).

### 2. Add Postgres

1. In the same project, choose **New → Database → Add PostgreSQL**. Use Postgres 17 if the template offers a version choice.
2. Open the Postgres service's **Variables** tab and copy `DATABASE_URL`. It starts with `postgresql://`.

### 3. Set the app's variables

Open the app service's **Variables** tab and set:

| Variable | Value |
|---|---|
| `DATABASE_URL` | The Postgres `DATABASE_URL` with the scheme changed to `postgresql+asyncpg://`. Example: `postgresql+asyncpg://postgres:<pw>@postgres.railway.internal:5432/railway`. Use the internal host (`*.railway.internal`) when both services are in the same project. |
| `AW_ROLE` | `all` |
| `AW_API_DB_PASSWORD` | Strong random value (see Before you start) |
| `AW_ENGINE_DB_PASSWORD` | Strong random value, different from the one above |
| `SECRET_KEYS` | Your own keyring (see Before you start). Never the development default |

Railway injects `PORT`. The Dockerfile listens on it. Leave `PORT` unset.

Optional: `LOG_LEVEL` (default `INFO`), `RSS_WARN_MB` (default `250`), `RSS_CHECK_INTERVAL_S` (default `30`), `SHUTDOWN_GRACE_S` (default `25`: on shutdown the worker waits this long for running Steps before abandoning them to lease recovery; the host's stop timeout must be longer).

Email: set `BREVO_API_KEY` to send through Brevo's HTTPS API (Railway blocks SMTP). Without it, email is written to the log. `EMAIL_FROM_ADDRESS` must be a sender verified with Brevo (default `noreply@example.com`, which is not). `EMAIL_FROM_NAME` (default `AutoWorkflows`) and `EMAIL_REPLY_TO` are optional. The platform budget is 250 Workflow emails and 50 account emails a day (`AW_PLATFORM_EMAILS_WORKFLOW_PER_DAY`, `AW_PLATFORM_EMAILS_ACCOUNT_PER_DAY`).

`DATABASE_URL` belongs to the migration owner (the Railway `postgres` superuser). The app connects as the `aw_api` and `aw_engine` roles, which migration 0002 creates with the passwords above. The migration needs superuser rights because it creates roles with `BYPASSRLS`.

### 4. Tune Postgres

The production budget is `max_connections=20`, `shared_buffers=64MB` and `work_mem=2MB`. Local compose already uses these values through its `command:` line. On Railway, set them in the database itself. Connect with `psql` (use the Railway Postgres connection info, or the Railway **Connect** tab) and run:

```sql
ALTER SYSTEM SET max_connections = 20;
ALTER SYSTEM SET shared_buffers = '64MB';
ALTER SYSTEM SET work_mem = '2MB';
```

Then restart the Postgres service in Railway (**Settings → Restart**). `max_connections` and `shared_buffers` need a restart. Verify after the restart:

```sql
SHOW max_connections;  -- 20
SHOW shared_buffers;   -- 64MB
SHOW work_mem;         -- 2MB
```

If `ALTER SYSTEM` is refused, stop and check the Railway Postgres image and your role before continuing. The app will still start, but it will not match the memory budget.

### 5. Deploy and verify

1. Trigger a deploy of the app service (it may already be building from step 1). The first start runs the migrations, so watch the deploy logs for `Running upgrade` lines and then `Application startup complete`.
2. Under **Settings → Networking**, generate a public domain, `<app>.up.railway.app`.
3. Check the health endpoint:

   ```sh
   curl -s https://<app>.up.railway.app/api/v1/health
   # {"status":"ok","app":"ok","database":"ok"}
   ```

4. Open `https://<app>.up.railway.app/` in a browser to check that the SPA is served from the same origin.

If health returns 503 with `"database":"error"`, check `DATABASE_URL` first. The most common mistakes are the unchanged `postgresql://` scheme and the public host used where the internal host belongs.

## Observability

The engine sends its metrics and Run traces over OTLP/HTTP. Exporters are configured only through the standard `OTEL_*` environment variables. Nothing is exported unless an endpoint is set. The engine has no AW-specific setting for this.

- Traces are sent when `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` or `OTEL_EXPORTER_OTLP_ENDPOINT` is set and not empty.
- Metrics are sent when `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` or `OTEL_EXPORTER_OTLP_ENDPOINT` is set and not empty.
- Logs are always JSON on stdout. Each line carries `run_id`, `step_id`, `attempt` and `trace_id` when the line belongs to a Step.

No metric or span carries a Workspace or Workflow label. The metric names and labels are listed in `src/autoworkflows/infra/metrics.py`.

### Production: Grafana Cloud Free

Set these on the app service, next to the variables above. Copy the endpoint and instance id from the Grafana Cloud OTLP connection page. The token needs the metrics and traces write scopes.

| Variable | Value |
|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Your stack's OTLP gateway, for example `https://otlp-gateway-<region>.grafana.net/otlp` |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | `http/protobuf` |
| `OTEL_EXPORTER_OTLP_HEADERS` | `Authorization=Basic%20<base64 of "<instance id>:<token>">` |
| `OTEL_SERVICE_NAME` | `autoworkflows` (optional) |

The `%20` is a URL-encoded space, which the OpenTelemetry SDK expects in this variable. Keep the token in the platform's variable store, as for the other secrets.

### Local: the `observability` profile

The compose file has an opt-in profile with an OpenTelemetry collector, Prometheus, Grafana (with a provisioned Prometheus and Jaeger datasource and the engine dashboard) and Jaeger. The app sends to the collector only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set in the environment:

```sh
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318 docker compose --profile observability up --build
```

Then open Grafana at http://localhost:3000 (`admin` / `admin`, local only), Jaeger at http://localhost:16686, and Prometheus at http://localhost:9090. Every port is bound to 127.0.0.1. The configuration is in `deploy/observability/`. Without the profile, leave the variable unset: the app's endpoint is empty and it exports nothing.

Metrics reach Prometheus after the first export interval, which is 15 s in compose. The dashboard shows queue depth, queue lag, Attempt duration, Attempt errors, lease expiries, deferrals and Run outcomes.

## Measuring memory

Measure on the free host, with the app idle and then under load, and record the results in `docs/design.md`, section 9 (Measured limits).

**App RSS, Railway.** The watchdog logs a WARNING when the process RSS exceeds `RSS_WARN_MB`, checked every `RSS_CHECK_INTERVAL_S`. It logs nothing below the threshold. To read RSS values below 250 MB, set `RSS_WARN_MB=1` for the measurement, watch the deploy logs for `RSS <n> MB exceeds the 1.0 MB warning threshold` lines (one every 30 s), record the values, and then set `RSS_WARN_MB` back to `250`.

- Idle: let the service run with no requests for 10 minutes (the free plan may sleep without outbound traffic, so keep it awake for the measurement) and record the RSS.
- Loaded: run a steady load for 2 minutes against `/api/v1/health` and the SPA index, for example `seq 3000 | xargs -P 20 -I{} curl -s -o /dev/null https://<app>.up.railway.app/api/v1/health`. Record the RSS at the end.

**Container memory, Railway.** The app service's **Metrics** tab and the Postgres service's **Metrics** tab show memory per service. Record idle and loaded values for both. These are container numbers, so they are not directly comparable with the process RSS in the logs.

**Local, with Docker.** `docker compose up --build`, then:

```sh
docker stats --no-stream   # app and db container memory
```

For the process RSS of a locally run app, read `VmRSS` from `/proc/<pid>/status` for the Python uvicorn process (not the `uv` wrapper).

Local numbers come from a developer machine, so they show the trend, not the Railway figure.

## Fallback: Render web plus Aiven Postgres

Use this if Railway's free plan is no longer viable. It runs the same image.

### Aiven Postgres

1. Create a free-plan PostgreSQL service on Aiven. Check the current free-tier terms and limits at deploy time, because they change.
2. Copy the service URI. It looks like `postgres://avnadmin:<pw>@<host>:<port>/defaultdb?sslmode=require`.
3. Convert it for the app:
   - scheme: `postgresql://` becomes `postgresql+asyncpg://`
   - SSL: Aiven requires SSL. Replace `sslmode=require` with `ssl=require` (asyncpg reads `ssl`, not `sslmode`).
   - Result: `postgresql+asyncpg://avnadmin:<pw>@<host>:<port>/defaultdb?ssl=require`
4. Apply the Postgres tuning. Try the `ALTER SYSTEM` statements from the Railway section first. If Aiven refuses them, set `max_connections`, `shared_buffers` and `work_mem` in the service's **Advanced configuration** in the Aiven console. Then verify with `SHOW` as above.

**Must verify before relying on this fallback:** migration 0002 runs `CREATE ROLE` and `ALTER ROLE ... BYPASSRLS`. Setting `BYPASSRLS` needs superuser rights. Aiven's `avnadmin` is not a true superuser. Before deploying, run the migration against an Aiven database and confirm it succeeds. If it fails, the fallback cannot create the `aw_api` and `aw_engine` roles, and it needs a different approach. Do not assume it works.

### Render web service

1. Create a **New → Web Service** from this repository, with **Runtime: Docker** and the repository's `Dockerfile`.
2. Set the health check path to `/api/v1/health`.
3. Set the environment variables: `DATABASE_URL` (the Aiven URL from above), `AW_ROLE=all`, `AW_API_DB_PASSWORD`, `AW_ENGINE_DB_PASSWORD`. Render sets `PORT`, which the image reads.
4. Deploy, then check `https://<service>.onrender.com/api/v1/health` as in step 5 of the Railway section.

Render's free web service has a small RAM allowance and spins down when idle. Check the current limits and re-measure with the steps above, because the memory budget was set against Railway.

## Rotating the encryption key

Rotation needs no downtime. The keyring keeps every key until no row uses the old one (spec "Secrets").

1. **Prepend the new key.** Generate one with `echo "v2:$(openssl rand -base64 32)"` and set `SECRET_KEYS` to `v2:<new>,v1:<old>`. The first entry encrypts from now on, and the old entry still decrypts. Use the next free version number.
2. **Deploy.** Every process (API and worker) must start with the new `SECRET_KEYS`. On start, the worker enqueues the `reencrypt_credentials` Job once for this key version (`dedupe_key` `reencrypt:v2`), if any credential or the canary is on an older key. The Job re-encrypts those rows in batches of `prune_batch_size` (default 1000), by id, with each batch in its own transaction. Rows still on the old key are the ones it moves.
3. **Wait for the Job.** Check the jobs table: `SELECT status, error FROM jobs WHERE dedupe_key = 'reencrypt:v2';`. It should say `succeeded`. A `failed` status means some rows could not be decrypted. Its error lists their ids. Those rows were not changed, and they must be fixed before the old key is removed. Typical causes are a key removed too early, or a corrupt row.
4. **Check.** Run the operator check against the production database:

   ```sh
   DATABASE_URL=<owner URL> SECRET_KEYS=<the keyring, as deployed> uv run python -m autoworkflows.ops.key_status
   ```

   It prints the number of rows per key version, for credentials and the canary. Exit 0 means every row is on the current key. Exit 1 means some row is still on an older key, so wait, or investigate the failed Job, and check again. Exit 2 means `SECRET_KEYS` is malformed.
5. **Remove the old key.** Only after exit 0, set `SECRET_KEYS` to `v2:<new>` and deploy again. The canary check at startup then confirms that the remaining keys decrypt.

A process that still runs the old keyring after step 2 can write a row under the old key after the Job has finished. This happens only during a rolling deploy. Step 4 catches it. The Job is not re-armed for the same key version, so after the old instances are gone, check the stale rows again, and if any remain, investigate before removing the old key.

## Known limits

- No backups. Losing the database resets the demo (see ADR-0010).
- The app runs migrations on every start (`alembic upgrade head`), so a failing migration stops the container from starting.
