# 04: Workspaces with RLS and tenant guards

**What to build:** Workspaces exist as the tenant unit, with Row-Level Security forced on every tenant table and composite tenant foreign keys (ADR-0005). The guard tests are in place so that no future table can ship without isolation.

**Blocked by:** 03 (Test harness and database clock)

**Status:** resolved

- [x] Workspaces, users and memberships tables exist (roles: owner, editor, viewer)
- [x] The request layer sets `app.workspace_id` per transaction with `set_config(..., true)`; with it missing, no rows are visible
- [x] Every tenant table has `UNIQUE (workspace_id, id)`, and foreign keys between tenant tables are composite
- [x] A catalog test fails the build if a non-allowlisted table lacks `workspace_id NOT NULL`, forced RLS, a policy, or composite tenant foreign keys
- [x] A cross-tenant test writes as Workspace A and checks that every tenant table reads empty as Workspace B

## Comments

- Implemented. New tenant tables must use `migrations/helpers.enable_tenant_rls` and register a factory in `tests/tenancy/registry.py`; the catalog guard enforces both.
