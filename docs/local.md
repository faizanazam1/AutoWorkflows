# Running AutoWorkflows locally

AutoWorkflows runs on one machine ([ADR-0010](adr/0010-local-only-no-deployment.md)). A hosted preview for looking at the UI is described in [deploy.md](deploy.md). The README's quickstart starts it. This page covers its settings, observability and rotating the encryption key.

The image runs `alembic upgrade head` and then uvicorn on `$PORT`, with `AW_ROLE=all`. The health endpoint is `GET /api/v1/health`. It returns 200 with `{"status":"ok","app":"ok","database":"ok"}` and 503 when the database is unreachable. `GET /api/v1/system` returns the version and the same health summary, and answers 200 even when the database is down (the About box in Settings uses it).

There is no login ([ADR-0012](adr/0012-no-accounts-single-local-owner.md)). Opening http://localhost:8000 lands on the dashboard. The app is protected by where it listens: compose publishes the port on `127.0.0.1` only, and `/api` and the SPA refuse a Host header that is not `localhost`, `127.0.0.1` or `[::1]`. Webhook URLs and Wait resume URLs (`/hooks/...`) are exempt from that check so tunnels work.

## Settings

`docker-compose.yml` sets everything the app needs. To run the app from the checkout instead (`uv run uvicorn autoworkflows.main:app`), copy `.env.example` to `.env`; its values match the compose database on `localhost:5432`.

- `SECRET_KEYS` is a comma-separated list of `vN:<base64>` entries, each key 32 random bytes. The first entry encrypts new credentials, and every entry decrypts. The app refuses to start when it is unset or malformed, and when the keys cannot decrypt its canary row. The value in `.env.example` and `docker-compose.yml` is public, which is fine for local data. Losing every key that encrypted stored credentials makes them unreadable.
- `DATABASE_URL` belongs to the migration owner. The app connects as the `aw_api` and `aw_engine` roles, which migration 0002 creates with `AW_API_DB_PASSWORD` and `AW_ENGINE_DB_PASSWORD`. The migration user must be a superuser or have `CREATEROLE` and `BYPASSRLS` (as Neon's owner role does), because it creates `aw_engine` with `BYPASSRLS`. A `postgres://` URL with libpq's `sslmode` (as hosted providers give it) is accepted and converted for asyncpg.
- `PUBLIC_BASE_URL` (default `http://localhost:<PORT>`, so `http://localhost:8000`) is the origin that webhook URLs, Wait resume URLs and the error workflow's `run_url` are built from. Set it to your tunnel's address when a service outside your machine must call a webhook.
- `AW_PROXY_SECRET` (default unset): the hosted preview only ([deploy.md](deploy.md)). When set, every request except `/hooks/` and the health check must carry it in the `X-AW-Proxy-Secret` header, and the public development `SECRET_KEYS` is refused.
- `AW_ACCESS_TEAM_DOMAIN` and `AW_ACCESS_AUD` (default unset): the hosted preview only ([deploy.md](deploy.md), [ADR-0017](adr/0017-hosted-preview-one-workspace-per-access-email.md)). With both set, every request except `/hooks/` and the health check must carry a valid Cloudflare Access token (the `Cf-Access-Jwt-Assertion` header, checked against the team's public keys), and each signed-in email gets its own Workspace. Set both or neither; they also need `AW_PROXY_SECRET`, or the app refuses to start. Unset, the app keeps its one local Workspace.
- `AW_ALLOWED_HOSTS` (default empty): extra Host names, comma-separated, that `/api` and the SPA accept, for example the name of a reverse proxy you put in front of the app yourself.
- `QUOTA_RUNS_PER_HOUR`, `QUOTA_STEPS_PER_MINUTE`, `QUOTA_MAX_WORKFLOWS`, `QUOTA_MAX_CREDENTIALS` and `QUOTA_MIN_TRIGGER_INTERVAL_S` (default unset, no limit): per-Workspace quotas for the hosted preview ([ADR-0018](adr/0018-hosted-preview-per-workspace-quotas.md)). Over the Run quota a start is refused with 429 `run_quota`; over the Steps quota a Step waits its turn; over a count quota a create gets 409 `quota_exceeded`; a cron or polling Trigger more frequent than the minimum interval is refused.
- `RETENTION_DAYS` (default `30`): how long finished Runs are kept before the hourly prune Job deletes them.
- `WORKER_CONCURRENCY` (default `16`): Steps one worker runs at once.
- `HTTP_STRICT_NETWORK` (default `false`): the HTTP node may call any address and port, including `localhost` and private networks. Set `true` to allow only ports 80 and 443 on public addresses. The setting also applies to the IMAP source of a polling Trigger and to `smtp` Credentials: their hosts must pass the address rules, but not the 80/443 port rule, because IMAP and SMTP use other ports. It does not apply to the fallback SMTP server in `SMTP_HOST`.
- Optional: `LOG_LEVEL` (default `INFO`), `SHUTDOWN_GRACE_S` (default `25`: on shutdown the worker waits this long for running Steps before abandoning them to lease recovery).

Postgres in compose runs with its default settings. One `all` process has two connection pools, each with 10 connections and up to 10 more under load, plus a few LISTEN connections.

### Email

The Email node picks its transport in this order:

1. A Credential chosen on the Node. An `smtp` Credential sends through that SMTP server. A `resend` Credential sends through Resend's API, with the API key and one sender address (`from`).
2. Brevo, when `BREVO_API_KEY` is set.
3. The fallback SMTP server, when `SMTP_HOST` is set (compose sets it to the local mail catcher).
4. Otherwise the message is written to the server log and is not sent.

Any recipient is allowed; the Node's `to` field takes one or more addresses, up to 100.

The Node's output has `delivery`, which says how the message left: `smtp`, `resend`, `brevo` or `logged`. A `logged` send also has a `note` that says no mail server is configured. The Email node in the editor shows a "Logged only, not sent" badge on that Output, with the note as its tooltip. A send that is already recorded in a Run is not sent again when that Run is replayed. Brevo has no idempotency key, so a crash between the send and the record can still send twice. Resend's `Idempotency-Key` closes that gap.

The compose file starts a mail catcher (Mailpit). Its web page is at http://127.0.0.1:8025. To send through it from an Email node, create an `smtp` Credential on the Credentials page with host `mailcatcher`, port `1025` and security `none`. To send real email, use the Credential form with your provider's SMTP host, or set `BREVO_API_KEY` and an `EMAIL_FROM_ADDRESS` that is a sender verified with Brevo (the default `noreply@example.com` is not). `EMAIL_FROM_NAME` (default `AutoWorkflows`) and `EMAIL_REPLY_TO` are optional. SMTP settings for the fallback server are `SMTP_HOST`, `SMTP_PORT` (default 1025), `SMTP_USERNAME`, `SMTP_PASSWORD` and `SMTP_SECURITY` (`none`, `starttls` or `ssl`).

## Integrations

Credentials are made on the Credentials page. Each one has a kind, and a Node or a Trigger names one Credential. The secret is encrypted with the rest of the Credentials. The Credentials list shows one line of detail under each name, the display value. It is not secret. For a Google service account it reads `Share sheets with <email>`. For `smtp` and `imap` it is `username@host:port` (or `host:port` with no username). For `openai_compatible` it is the base URL, and for `resend` it is the sender address. A Credential saved before this line existed shows nothing until its secret is replaced.

### Google Sheets

1. In Google Cloud, create a service account in a project where the Google Sheets API is enabled. Create a JSON key for it and download the key file.
2. On the Credentials page, create a `google_service_account` Credential. Paste the whole key file into "Service account key (JSON)". "Scopes" defaults to `https://www.googleapis.com/auth/spreadsheets`. Change it only for other Google APIs.
3. Share each spreadsheet with the service account's email, the address the Credentials page shows. The service account can read and write only the sheets shared with it. A 403 from the Google Sheets node names this address.
4. Use the Credential in a Google Sheets node, with the `append_rows` or `read_range` operation. The same Credential works in an HTTP node, and in an HTTP polling Trigger, for other Google APIs whose scopes the Credential includes.

Each Google Sheets call is paced at 60 a minute per Credential.

### Gmail and IMAP

A polling Trigger with `source` `imap` reads a mailbox. Its config is `mailbox` (default `INBOX`), `search` (`ALL`, `UNSEEN`, `FROM <address>` or `SUBJECT <text>`, default `ALL`) and `interval_s`. Its Credential is an `imap` Credential with a host, port, username, password and security. The security defaults to SSL.

For Gmail, use host `imap.gmail.com`, port `993`, security SSL, your address as the username, and an app password as the password. An app password needs 2-Step Verification on the account, and an administrator of a Google Workspace account can turn app passwords off.

- Polling never marks mail as read. Messages are fetched with `BODY.PEEK`, and attachments are read from the server but their content is not kept.
- Each poll looks at the newest 50 messages that match `search`. It starts a Run for each one it has not seen, at most 50 Runs a poll.
- The first poll is a Baseline. It records the mail that is already there and starts no Runs.
- A message is identified by its mailbox's UIDVALIDITY and UID. If the server renumbers the mailbox (its UIDVALIDITY changes), the next poll is a new Baseline, so it does not start a Run for every message.
- After 10 consecutive failed polls the Trigger is disabled.

### AI

The AI Node has one Credential kind per provider. `anthropic`, `openai` and `gemini` take an `api_key`. `openai_compatible` takes a `base_url` and an optional `api_key`. The provider is the kind of the Credential the Node names, so the Node has no provider field.

For a local model server such as Ollama or LM Studio, create an `openai_compatible` Credential. Its base URL is the server's OpenAI-compatible address, including `/v1`, for example `http://localhost:11434/v1` for Ollama. The Node appends `/chat/completions` to it. Leave the key empty. Local addresses are allowed by default, and they are refused when `HTTP_STRICT_NETWORK=true`.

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
