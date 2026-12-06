# Deploying the hosted demo

AutoWorkflows is deployed by its author only. The hosted demo runs on one Oracle Cloud Always Free VM: the repository's image, Postgres 17 and Caddy for HTTPS, started from `deploy/compose.prod.yml` ([ADR-0011](adr/0011-host-on-an-always-free-vm.md)). Railway's Hobby plan is the documented paid alternative. Self-hosting is not supported (ADR-0010).

The image runs `alembic upgrade head` and then uvicorn on `$PORT`, with `AW_ROLE=all`. The health endpoint is `GET /api/v1/health`. It returns 200 with `{"status":"ok","app":"ok","database":"ok"}` and 503 when the database is unreachable.

## Before you start

- Every secret is generated on the server and kept there: three database passwords and the credential keyring. The defaults in `Settings` and `.env.example` (`aw_api_dev`, `aw_engine_dev`, the development `SECRET_KEYS`) are public and for local development only. Never deploy with them, and never commit a real one.
- `SECRET_KEYS` is a comma-separated list of `vN:<base64>` entries, each key 32 random bytes. The first entry encrypts new credentials, and every entry decrypts. The app refuses to start when it is unset or malformed, and when the keys cannot decrypt its canary row.
- To rotate a key, add the new key as the first entry and keep the old one after it (see "Rotating the encryption key"). Losing every key that encrypted stored credentials makes them unreadable.
- `PUBLIC_BASE_URL` must be the public `https://` origin. Webhook URLs, Wait resume URLs, email links and the error workflow's `run_url` are built from it.

## Oracle Cloud Always Free VM (primary)

### 1. Create the VM (by hand, in the Oracle console)

1. Sign up for Oracle Cloud. The sign-up asks for a card. Consider upgrading the account to Pay As You Go: Always Free resources stay free, and Oracle does not reclaim idle Always Free instances on such accounts (check the current terms).
2. Create a compute instance: shape **VM.Standard.A1.Flex** (Ampere, Arm), 2 OCPUs and 12 GB of memory are well inside the free allowance; image **Ubuntu 24.04**. Under SSH keys, either choose **Generate a key pair for me** and click **Save private key** (offered only once; without it you cannot log in), or paste a public key you already have. Log in later with `ssh -i <private-key-file> ubuntu@<public-ip>` (run `chmod 600` on the key file first on macOS or Linux). Under Networking, create a new VCN with a **public** subnet (the defaults are fine), turn on **Automatically assign public IPv4 address**, and leave IPv6 and network security groups off: this setup is IPv4-only and opens ports on the security list in the next step.
3. In the instance's subnet, add ingress rules to its security list (or network security group) for TCP 80 and TCP 443 from `0.0.0.0/0`. Keep SSH (22) open only as wide as you need.
4. Note the public IP. The host name can be `<ip-with-dashes>.sslip.io` (for 203.0.113.7: `203-0-113-7.sslip.io`), which resolves to the IP with no DNS setup. A domain of your own works the same: point an A record at the IP.

### 2. Prepare the server (over SSH)

Oracle's Ubuntu images ship an iptables rule set that rejects everything except SSH, in addition to the security list. Open 80 and 443 there too, and install Docker:

```sh
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT
sudo netfilter-persistent save
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"   # log out and back in afterwards
```

Check the rule position with `sudo iptables -L INPUT --line-numbers`: the ACCEPT rules must come before the final REJECT.

### 3. Configure

The repository is private, so give the server a read-only deploy key. On the server:

```sh
ssh-keygen -t ed25519 -f ~/.ssh/autoworkflows_deploy -N "" -C autoworkflows-vm
printf 'Host github.com\n  IdentityFile ~/.ssh/autoworkflows_deploy\n  IdentitiesOnly yes\n' >> ~/.ssh/config
cat ~/.ssh/autoworkflows_deploy.pub
```

Add the printed public key on GitHub under the repository's **Settings → Deploy keys → Add deploy key**, with **Allow write access** left off. Then:

```sh
git clone git@github.com:faizanazam1/autoworkflows.git
cd autoworkflows
git checkout <the branch or tag to deploy>
cp deploy/.env.prod.example deploy/.env.prod
chmod 600 deploy/.env.prod
```

Fill in `deploy/.env.prod` (git-ignored). Generate the secrets on the server, for example by appending them directly so they are never printed:

```sh
sed -i '/^POSTGRES_PASSWORD=$/d;/^AW_API_DB_PASSWORD=$/d;/^AW_ENGINE_DB_PASSWORD=$/d;/^SECRET_KEYS=$/d' deploy/.env.prod
{
  echo "POSTGRES_PASSWORD=$(openssl rand -hex 32)"
  echo "AW_API_DB_PASSWORD=$(openssl rand -hex 32)"
  echo "AW_ENGINE_DB_PASSWORD=$(openssl rand -hex 32)"
  echo "SECRET_KEYS=v1:$(openssl rand -base64 32)"
} >> deploy/.env.prod
```

Then set `DOMAIN` (the host name, without `https://`). Optional: `BREVO_API_KEY` and a Brevo-verified `EMAIL_FROM_ADDRESS` to send email (without a key, email is written to the log), and the `OTEL_*` variables (see "Observability"). Hex passwords need no escaping in the database URL.

### 4. Start

```sh
docker compose -f deploy/compose.prod.yml --env-file deploy/.env.prod up -d --build
docker compose -f deploy/compose.prod.yml --env-file deploy/.env.prod logs -f app
```

The first start builds the image (a few minutes on the Arm VM), runs the migrations (`Running upgrade` lines) and then logs `Application startup complete`. Caddy obtains the certificate on the first request to the domain.

Only Caddy publishes ports (80 and 443). The app is not reachable directly, which matters because it trusts `X-Forwarded-For` from any peer. Postgres is reachable only from the app. The memory budget (`max_connections=20`, `shared_buffers=64MB`, `work_mem=2MB`) is set on Postgres's command line in the compose file, so no `ALTER SYSTEM` step is needed.

### 5. Verify

```sh
curl -s https://<DOMAIN>/api/v1/health
# {"status":"ok","app":"ok","database":"ok"}
```

Open `https://<DOMAIN>/` and choose "Try the demo". From a machine with the repository, the smoke test runs against the live site:

```sh
cd frontend && SMOKE_BASE_URL=https://<DOMAIN> npm run e2e
```

### 6. Update and operate

- **Deploy a new version:** `git pull` (or check out the new ref), then the `up -d --build` command from step 4. The app stops with a 40 s grace period (`stop_grace_period`), longer than `SHUTDOWN_GRACE_S` (25 s), so running Steps finish or are recovered through their leases.
- **Logs:** `docker compose -f deploy/compose.prod.yml --env-file deploy/.env.prod logs app` (JSON lines).
- **Restart after a reboot:** every service has `restart: unless-stopped`, and Docker starts on boot.
- **OS updates:** `sudo apt update && sudo apt upgrade`, then reboot when the kernel changes.
- **Disk:** the database lives in the `autoworkflows_pgdata` volume. The space guard watches the database size; `docker system df` shows the host side. Remove old images with `docker image prune`.

## Railway (paid alternative)

Railway's free plan cannot host the engine: its workers are never idle, so they never sleep and exceed its monthly credit (ADR-0011). The Hobby plan (about $5 a month) runs it unchanged. `railway.json` selects the Dockerfile builder, the health check at `/api/v1/health` and the `ON_FAILURE` restart policy.

Set `PUBLIC_BASE_URL` to the service's `https://<app>.up.railway.app` origin as well as the variables below. Railway's stop timeout must be longer than `SHUTDOWN_GRACE_S` (25 s).

#### 1. Create the project

1. In Railway, choose **New Project → Deploy from GitHub repo** and select this repository. Railway reads `railway.json`, which selects the Dockerfile builder, the health check at `/api/v1/health` and the `ON_FAILURE` restart policy.
2. Do not deploy yet. Add the database first (step 2).

#### 2. Add Postgres

1. In the same project, choose **New → Database → Add PostgreSQL**. Use Postgres 17 if the template offers a version choice.
2. Open the Postgres service's **Variables** tab and copy `DATABASE_URL`. It starts with `postgresql://`.

#### 3. Set the app's variables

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

#### 4. Tune Postgres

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

#### 5. Deploy and verify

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

Set these in `deploy/.env.prod` on the VM (or as Railway service variables). Copy the endpoint and instance id from the Grafana Cloud OTLP connection page. The token needs the metrics and traces write scopes.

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

Record idle and loaded memory in `docs/design.md`, section 9 (Measured limits).

**App RSS.** The watchdog logs a WARNING when the process RSS exceeds `RSS_WARN_MB`, checked every `RSS_CHECK_INTERVAL_S` (30 s). To read values below 250 MB, set `RSS_WARN_MB=1` in `deploy/.env.prod`, recreate the app (`up -d`), and read the `RSS <n> MB exceeds the 1.0 MB warning threshold` lines in the app's logs. Set it back to `250` afterwards.

- Idle: no requests for 10 minutes, then record the RSS.
- Loaded: run a steady load for 2 minutes, for example `seq 3000 | xargs -P 20 -I{} curl -s -o /dev/null https://<DOMAIN>/api/v1/health`, and record the RSS at the end.

**Container memory.** On the VM, `docker stats --no-stream` shows the memory of the app, Postgres and Caddy containers. Record idle and loaded values for each. These are container numbers, so they are not directly comparable with the process RSS.

**Locally,** `docker compose up --build`, then `docker stats --no-stream`. For a locally run app, read `VmRSS` from `/proc/<pid>/status` for the Python uvicorn process (not the `uv` wrapper). Local numbers come from a developer machine, so they show the trend, not the VM figure.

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

- No backups. Losing the database (the VM's boot disk) resets the demo (see ADR-0010).
- The app runs migrations on every start (`alembic upgrade head`), so a failing migration stops the container from starting.
- One VM: a reboot or an Oracle maintenance event takes the demo down until Docker restarts it. Runs in progress are recovered through their leases when the worker comes back.
