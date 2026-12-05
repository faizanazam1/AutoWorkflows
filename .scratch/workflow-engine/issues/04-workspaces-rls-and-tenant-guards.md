# 04: Workspaces with RLS and tenant guards

**What to build:** Workspaces exist as the tenant unit, with Row-Level Security forced on every tenant table and composite tenant foreign keys (ADR-0005). The guard tests are in place so that no future table can ship without isolation.

**Blocked by:** 03 (Test harness and database clock)

**Status:** ready-for-agent

- [ ] Workspaces, users and memberships tables exist (roles: owner, editor, viewer)
- [ ] The request layer sets `app.workspace_id` per transaction with `set_config(..., true)`; with it missing, no rows are visible
- [ ] Every tenant table has `UNIQUE (workspace_id, id)`, and foreign keys between tenant tables are composite
- [ ] A catalog test fails the build if a non-allowlisted table lacks `workspace_id NOT NULL`, forced RLS, a policy, or composite tenant foreign keys
- [ ] A cross-tenant test writes as Workspace A and checks that every tenant table reads empty as Workspace B
