# Running AutoWorkflows locally

AutoWorkflows runs on one machine only; it is not deployed anywhere ([ADR-0010](adr/0010-local-only-no-deployment.md)). The README's quickstart starts it. This page covers its settings, observability, measuring memory and rotating the encryption key.

The image runs `alembic upgrade head` and then uvicorn on `$PORT`, with `AW_ROLE=all`. The health endpoint is `GET /api/v1/health`. It returns 200 with `{"status":"ok","app":"ok","database":"ok"}` and 503 when the database is unreachable.

## Settings

`docker-compose.yml` sets everything the app needs. To run the app from the checkout instead (`uv run uvicorn autoworkflows.main:app`), copy `.env.example` to `.env`; its values match the compose database on `localhost:5432`.

- `SECRET_KEYS` is a comma-separated list of `vN:<base64>` entries, each key 32 random bytes. The first entry encrypts new credentials, and every entry decrypts. The app refuses to start when it is unset or malformed, and when the keys cannot decrypt its canary row. The value in `.env.example` and `docker-compose.yml` is public, which is fine for local data. Losing every key that encrypted stored credentials makes them unreadable.
- `DATABASE_URL` belongs to the migration owner. The app connects as the `aw_api` and `aw_engine` roles, which migration 0002 creates with `AW_API_DB_PASSWORD` and `AW_ENGINE_DB_PASSWORD`. The migration needs superuser rights because it creates roles with `BYPASSRLS`.
- `PUBLIC_BASE_URL` (default `http://localhost:8000`) is the origin that webhook URLs, Wait resume URLs, email links and the error workflow's `run_url` are built from.
- Optional: `LOG_LEVEL` (default `INFO`), `RSS_WARN_MB` (default `250`), `RSS_CHECK_INTERVAL_S` (default `30`), `SHUTDOWN_GRACE_S` (default `25`: on shutdown the worker waits this long for running Steps before abandoning them to lease recovery).
- Quotas are set with `AW_QUOTA_<NAME>` variables (design doc, section 8.7). None can be unlimited.

Postgres runs with `max_connections=20`, `shared_buffers=64MB` and `work_mem=2MB`, set on its command line in `docker-compose.yml`. These values come from the former hosted plan's memory budget (ADR-0010, "Decisions that came from the hosted plan"). One `all` process uses at most 12 connections.

### Email

Without `BREVO_API_KEY`, email is written to the log, which is the normal local setup. To send real email, set `BREVO_API_KEY` and an `EMAIL_FROM_ADDRESS` that is a sender verified with Brevo (the default `noreply@example.com` is not). `EMAIL_FROM_NAME` (default `AutoWorkflows`) and `EMAIL_REPLY_TO` are optional. The platform budget is 250 Workflow emails and 50 account emails a day (`AW_PLATFORM_EMAILS_WORKFLOW_PER_DAY`, `AW_PLATFORM_EMAILS_ACCOUNT_PER_DAY`).

## Observability

The engine sends its metrics and Run traces over OTLP/HTTP. Exporters are configured only through the standard `OTEL_*` environment variables. Nothing is exported unless an endpoint is set. The engine has no AW-specific setting for this.

- Traces are sent when `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` or `OTEL_EXPORTER_OTLP_ENDPOINT` is set and not empty.
- Metrics are sent when `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` or `OTEL_EXPORTER_OTLP_ENDPOINT` is set and not empty.
- Logs are always JSON on stdout. Each line carries `run_id`, `step_id`, `attempt` and `trace_id` when the line belongs to a Step.

No metric or span carries a Workspace or Workflow label. The metric names and labels are listed in `src/autoworkflows/infra/metrics.py`.

### The `observability` profile

The compose file has an opt-in profile with an OpenTelemetry collector, Prometheus, Grafana (with a provisioned Prometheus and Jaeger datasource and the engine dashboard) and Jaeger. The app sends to the collector only when `OTEL_EXPORTER_OTLP_ENDPOINT` is set in the environment:

```sh
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318 docker compose --profile observability up --build
```

Then open Grafana at http://localhost:3000 (`admin` / `admin`), Jaeger at http://localhost:16686, and Prometheus at http://localhost:9090. Every port is bound to 127.0.0.1. The configuration is in `observability/`. Without the profile, leave the variable unset: the app's endpoint is empty and it exports nothing.

Metrics reach Prometheus after the first export interval, which is 15 s in compose. The dashboard shows queue depth, queue lag, Attempt duration, Attempt errors, lease expiries, deferrals and Run outcomes.

## Measuring memory

Results go in `docs/design.md`, section 9 (Measured limits).

**App RSS.** The watchdog logs a WARNING when the process RSS exceeds `RSS_WARN_MB`, checked every `RSS_CHECK_INTERVAL_S` (30 s). It reads `/proc/self/status`, so it works only on Linux (inside the container). To read values below 250 MB, set `RSS_WARN_MB=1` for the app in `docker-compose.yml`, recreate it (`docker compose up -d app`), and read the `RSS <n> MB exceeds the 1.0 MB warning threshold` lines in `docker compose logs app`. Set it back afterwards.

- Idle: no requests for 10 minutes, then record the RSS.
- Loaded: run a steady load for 2 minutes, for example `seq 3000 | xargs -P 20 -I{} curl -s -o /dev/null http://localhost:8000/api/v1/health`, and record the RSS at the end.

**Container memory.** `docker stats --no-stream` shows the memory of the app and Postgres containers. These are container numbers, so they are not directly comparable with the process RSS. For an app run from the checkout on Linux, read `VmRSS` from `/proc/<pid>/status` for the Python uvicorn process (not the `uv` wrapper).

## Rotating the encryption key

Rotation needs no downtime. The keyring keeps every key until no row uses the old one (spec "Secrets").

1. **Prepend the new key.** Generate one with `echo "v2:$(openssl rand -base64 32)"` and set `SECRET_KEYS` to `v2:<new>,v1:<old>`. The first entry encrypts from now on, and the old entry still decrypts. Use the next free version number.
2. **Restart.** Every process (API and worker) must start with the new `SECRET_KEYS`. On start, the worker enqueues the `reencrypt_credentials` Job once for this key version (`dedupe_key` `reencrypt:v2`), if any credential or the canary is on an older key. The Job re-encrypts those rows in batches of `prune_batch_size` (default 1000), by id, with each batch in its own transaction.
3. **Wait for the Job.** Check the jobs table: `SELECT status, error FROM jobs WHERE dedupe_key = 'reencrypt:v2';`. It should say `succeeded`. A `failed` status means some rows could not be decrypted. Its error lists their ids. Those rows were not changed, and they must be fixed before the old key is removed. Typical causes are a key removed too early, or a corrupt row.
4. **Check.** Run the operator check against the database:

   ```sh
   DATABASE_URL=<owner URL> SECRET_KEYS=<the keyring in use> uv run python -m autoworkflows.ops.key_status
   ```

   It prints the number of rows per key version, for credentials and the canary. Exit 0 means every row is on the current key. Exit 1 means some row is still on an older key, so wait, or investigate the failed Job, and check again. Exit 2 means `SECRET_KEYS` is malformed.
5. **Remove the old key.** Only after exit 0, set `SECRET_KEYS` to `v2:<new>` and restart. The canary check at startup then confirms that the remaining keys decrypt.

A process still running the old keyring after step 2 can write a row under the old key after the Job has finished. This only happens if several processes run with different keyrings at once; step 4 catches it. The Job is not re-armed for the same key version, so if stale rows remain, investigate before removing the old key.

## Known limits

- No backups. `docker compose down -v` deletes the database volume.
- The app runs migrations on every start (`alembic upgrade head`), so a failing migration stops the container from starting.
- The app port is published on all interfaces (`8000:8000`), and the app trusts `X-Forwarded-For` from any peer, a leftover from running behind a proxy (ADR-0010). Other machines on your network can reach it; bind it to `127.0.0.1:8000:8000` if that matters.
