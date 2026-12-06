# 37: Quotas

**What to build:** Per-Workspace limits stop abuse, and their error messages explain themselves.

**Blocked by:** 13 (Engine tracer bullet), 12 (Publish, versions, enable, archive and rollback)

**Status:** resolved

- [x] The spec's quota table is enforced, with values in settings that env vars can override but never set to unlimited
- [x] An exhausted daily quota rejects new Runs with 429, naming the quota and when it resets
- [x] Steps already running finish
- [x] Limits on Workflows and Nodes per Workflow are checked at save and Publish
- Lead (code review): the `AW_QUOTA_*` settings for HTTP, Discord, webhook, Loop items, minimum schedule interval and maximum run timeout were defined but not read; they are now enforced (`tests/test_quota_settings.py`). The interval quota is checked when a Trigger is saved, not when it fires, so raising it does not disable existing Triggers.
