# 40: Discord Node

**What to build:** Authors post to Discord without exposing their webhook URL.

**Blocked by:** 32 (Credentials: encryption, binding, redaction), 23 (Retries and error classification), 38 (Outbound rate limits and Deferral)

**Status:** resolved

- [x] The Discord webhook URL is stored as a credential
- [x] A Discord 429 honours `retry_after`
- [x] A `side_effects` row prevents a duplicate post on retry or Replay
- [x] Discord posts are rate-limited per Workspace at 20/min

## Comments

- Credential URL only; posts via the guarded client with `?wait=true`. Test seam: `DISCORD_WEBHOOK_ORIGINS` extended by a test fixture (production unchanged). The 20/min limit is the node's bucket constant; `Quotas.discord_per_min` is not wired. Replay tests for Discord and Email prove a done side-effect record suppresses a second send.
