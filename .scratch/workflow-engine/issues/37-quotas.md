# 37: Quotas

**What to build:** Per-Workspace limits stop abuse, and their error messages explain themselves.

**Blocked by:** 13 (Engine tracer bullet), 12 (Publish, versions, enable, archive and rollback)

**Status:** ready-for-agent

- [ ] The spec's quota table is enforced, with values in settings that env vars can override but never set to unlimited
- [ ] An exhausted daily quota rejects new Runs with 429, naming the quota and when it resets
- [ ] Steps already running finish
- [ ] Limits on Workflows and Nodes per Workflow are checked at save and Publish
