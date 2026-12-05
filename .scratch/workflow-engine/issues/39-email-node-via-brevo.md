# 39: Email Node via Brevo

**What to build:** Authors email themselves from Workflows, and sign-up emails work in production, through Brevo's HTTPS API.

**Blocked by:** 23 (Retries and error classification), 06 (Sign-up, verification and sessions), 37 (Quotas)

**Status:** ready-for-agent

- [ ] `EmailSender` gains a Brevo HTTPS backend, used when a key is configured; the console backend is used otherwise
- [ ] The Email Node sends only to the account's verified address
- [ ] A `side_effects` row keyed on the Lineage key prevents a duplicate send on retry or Replay
- [ ] The platform budget gives 250/day to Workflow emails and reserves 50/day for account emails; the per-Workspace limit is 10/day
- [ ] Provider errors are classified as retryable or fatal
