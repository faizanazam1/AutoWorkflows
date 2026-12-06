# 39: Email Node via Brevo

**What to build:** Authors email themselves from Workflows, and sign-up emails work in production, through Brevo's HTTPS API.

**Blocked by:** 23 (Retries and error classification), 06 (Sign-up, verification and sessions), 37 (Quotas)

**Status:** resolved

- [x] `EmailSender` gains a Brevo HTTPS backend, used when a key is configured; the console backend is used otherwise
- [x] The Email Node sends only to the account's verified address
- [x] A `side_effects` row keyed on the Lineage key prevents a duplicate send on retry or Replay
- [x] The platform budget gives 250/day to Workflow emails and reserves 50/day for account emails; the per-Workspace limit is 10/day
- [x] Provider errors are classified as retryable or fatal

## Comments

- Ports `ctx.side_effect` and `ctx.email`; executors touch no DB. Brevo has no idempotency header, so the crash-between-send-and-record window can duplicate (documented). Platform counters in the global `platform_usage_counters`. The 50/day account share is enforced: sign-up/reset emails get 429 when it is used up. Budget is spent before the send. `EMAIL_FROM_ADDRESS` must be a Brevo-verified sender in production. Untested: a done side-effect record returning without a second send on Replay (Replay now exists — follow-up).
