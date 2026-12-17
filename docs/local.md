# Running AutoWorkflows locally

AutoWorkflows runs on one machine only; it is not deployed anywhere ([ADR-0010](adr/0010-local-only-no-deployment.md)). The README's quickstart starts it. This page covers its settings, observability and rotating the encryption key.

The image runs `alembic upgrade head` and then uvicorn on `$PORT`, with `AW_ROLE=all`. The health endpoint is `GET /api/v1/health`. It returns 200 with `{"status":"ok","app":"ok","database":"ok"}` and 503 when the database is unreachable. `GET /api/v1/system` returns the version and the same health summary, and answers 200 even when the database is down (the About box in Settings uses it).

There is no login ([ADR-0012](adr/0012-no-accounts-single-local-owner.md)). Opening http://localhost:8000 lands on the dashboard. The app is protected by where it listens: compose publishes the port on `127.0.0.1` only, and `/api` and the SPA refuse a Host header that is not `localhost`, `127.0.0.1` or `[::1]`. Webhook URLs and Wait resume URLs (`/hooks/...`) are exempt from that check so tunnels work.

## Settings

`docker-compose.yml` sets everything the app needs. To run the app from the checkout instead (`uv run uvicorn autoworkflows.main:app`), copy `.env.example` to `.env`; its values match the compose database on `localhost:5432`.

- `SECRET_KEYS` is a comma-separated list of `vN:<base64>` entries, each key 32 random bytes. The first entry encrypts new credentials, and every entry decrypts. The app refuses to start when it is unset or malformed, and when the keys cannot decrypt its canary row. The value in `.env.example` and `docker-compose.yml` is public, which is fine for local data. Losing every key that encrypted stored credentials makes them unreadable.
- `DATABASE_URL` belongs to the migration owner. The app connects as the `aw_api` and `aw_engine` roles, which migration 0002 creates with `AW_API_DB_PASSWORD` and `AW_ENGINE_DB_PASSWORD`. The migration needs superuser rights because it creates roles with `BYPASSRLS`.
- `PUBLIC_BASE_URL` (default `http://localhost:<PORT>`, so `http://localhost:8000`) is the origin that webhook URLs, Wait resume URLs and the error workflow's `run_url` are built from. Set it to your tunnel's address when a service outside your machine must call a webhook.
- `AW_ALLOWED_HOSTS` (default empty): extra Host names, comma-separated, that `/api` and the SPA accept, for example the name of a reverse proxy you put in front of the app yourself.
- `RETENTION_DAYS` (default `30`): how long finished Runs are kept before the hourly prune Job deletes them.
- `WORKER_CONCURRENCY` (default `16`): Steps one worker runs at once.
- `HTTP_STRICT_NETWORK` (default `false`): the HTTP node may call any address and port, including `localhost` and private networks. Set `true` to allow only ports 80 and 443 on public addresses.
- Optional: `LOG_LEVEL` (default `INFO`), `SHUTDOWN_GRACE_S` (default `25`: on shutdown the worker waits this long for running Steps before abandoning them to lease recovery).

Postgres in compose runs with its default settings. One `all` process has two connection pools, each with 10 connections and up to 10 more under load, plus a few LISTEN connections.

### Email

The Email node picks its transport in this order: the `smtp` Credential chosen on the Node, then Brevo when `BREVO_API_KEY` is set, then the fallback `SMTP_HOST` (compose sets it to the local mail catcher), then the log. Any recipient is allowed; the Node's `to` field takes one or more addresses.

The compose file starts a mail catcher (Mailpit). Its web page is at http://127.0.0.1:8025. To send through it from an Email node, create an `smtp` Credential on the Credentials page with host `mailcatcher`, port `1025` and security `none`. To send real email, use the Credential form with your provider's SMTP host, or set `BREVO_API_KEY` and an `EMAIL_FROM_ADDRESS` that is a sender verified with Brevo (the default `noreply@example.com` is not). `EMAIL_FROM_NAME` (default `AutoWorkflows`) and `EMAIL_REPLY_TO` are optional. SMTP settings for the fallback server are `SMTP_HOST`, `SMTP_PORT` (default 1025), `SMTP_USERNAME`, `SMTP_PASSWORD` and `SMTP_SECURITY` (`none`, `starttls` or `ssl`).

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
- A database created by an older version of the app that had accounts keeps its old Workspaces, which the app no longer reaches. Reset it with `docker compose down -v`.
- Nothing limits what a Workflow can do except the machine: there are no quotas, and the HTTP node can reach your local network.
