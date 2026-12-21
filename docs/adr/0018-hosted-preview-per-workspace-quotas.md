# On the hosted preview, each Workspace has quotas

For the hosted preview ([ADR-0016](0016-hosted-preview-pages-render-neon.md)) only. Run locally, nothing changes: every quota is unset, and nothing is limited. [ADR-0010](0010-local-only-no-deployment.md) removed the earlier per-Workspace quotas; this brings back a smaller set, off by default.

Since [ADR-0017](0017-hosted-preview-one-workspace-per-access-email.md), anyone the Access policy lets in (now any Gmail address) gets a Workspace of their own. Every Workspace shares one free Render instance and one free Neon project. One person with a cron Trigger every minute, a Loop of HTTP calls, or a script posting to a webhook could use up Neon's storage and compute, keep the instance busy for everyone, and use the service as a request relay. Each Workflow's own `max_concurrent_runs` and each Node's outbound rate limit are set by that Workflow's author, so they protect no one from that author.

## How

Five settings, each unset by default (no limit), set in `render.yaml`:

| Setting | Hosted value | Where it is checked | Over it |
|---|---|---|---|
| `QUOTA_RUNS_PER_HOUR` | 60 | `create_run` (runs/creation.py), for every Run but a Child Run | Refused: `RunQuotaReached`, 429 `run_quota` from the API and webhook intake. Schedules, polling, Replays and Error workflows refuse it as they refuse a dropped Run. |
| `QUOTA_STEPS_PER_MINUTE` | 120 | The engine, before a Step's Attempt begins (engine/runtime.py) | Deferred, like an outbound rate limit: no Attempt, no retry spent. The Workspace slows down; nothing fails. |
| `QUOTA_MAX_WORKFLOWS` | 25 | Create, import, duplicate and starter routes (api/quotas.py) | 409 `quota_exceeded`. Archived Workflows do not count. |
| `QUOTA_MAX_CREDENTIALS` | 10 | Credential create | 409 `quota_exceeded`. |
| `QUOTA_MIN_TRIGGER_INTERVAL_S` | 300 | Cron and polling Trigger create and update | 422, the Trigger kind's existing `*_interval_too_short` code. Trigger configs stored before the quota keep working. |

- **The Run and Step quotas use the existing token buckets** (`rate_limit_buckets`, infra/rate_limits.py) with the keys `quota:runs` and `quota:steps`. A bucket refills continuously (60 an hour is one a minute, with a burst of 60), with the database clock (ADR-0008), and a take is one upsert, so concurrent starts never overdraw. No migration was needed.
- **Child Runs do not spend the Run quota.** A Loop over a Sub-workflow would otherwise spend the hour in one Run. The Steps quota bounds them.
- **Outbound HTTP is bounded by the Steps quota.** Each HTTP Node Step makes one request per Attempt, and an HTTP polling Trigger one per interval. A separate request quota would only repeat that bound.
- **The Run and Step quotas are process-wide values** (runs/quotas.py `configure`), set once at startup in `main.py`. The `runs` package cannot read the API's settings, and a Worker and `create_app` built in tests keep the defaults.
- **Count quotas take a transaction advisory lock** on the Workspace and the counted table before counting, so two concurrent creates cannot both take the last place.
- `RETENTION_DAYS` is 7 on the hosted preview, so finished Runs do not fill Neon's 0.5 GB.

The Neon project also has its own caps, set in the Neon console: 768 MB of logical size, 20 GB written and 4 GB of data transfer a month. Render's free instance hours cannot be capped and are shared with any other free service on the account.

## Consequences

- A person who hits a quota sees why, in the problem response, and when they can try again.
- The values are guesses for a preview: enough to try every feature, not enough to run a service on it. They are changed in `render.yaml` and take effect on the next deploy.
- Quotas apply per Workspace, so per email. Someone with many Gmail addresses gets that many shares; the 50-seat Access limit bounds that.

## Considered

- **Leaving it to the free plans' own limits.** Neon would suspend the project for everyone once its compute or storage ran out, so one person could end the preview for all.
- **Limits in the Pages Function.** It sees requests, not Runs or Steps: a single request can start a Loop of thousands of Steps.
- **Quota columns on the Workspace.** Per-Workspace values would need a migration and a way to set them. One value for all Workspaces is enough for a preview.
