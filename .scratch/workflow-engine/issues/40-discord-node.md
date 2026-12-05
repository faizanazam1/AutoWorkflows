# 40: Discord Node

**What to build:** Authors post to Discord without exposing their webhook URL.

**Blocked by:** 32 (Credentials: encryption, binding, redaction), 23 (Retries and error classification), 38 (Outbound rate limits and Deferral)

**Status:** ready-for-agent

- [ ] The Discord webhook URL is stored as a credential
- [ ] A Discord 429 honours `retry_after`
- [ ] A `side_effects` row prevents a duplicate post on retry or Replay
- [ ] Discord posts are rate-limited per Workspace at 20/min
