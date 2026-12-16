# RLS protects the API and executors, not the scheduling core

Row-Level Security is on from day one with `FORCE ROW LEVEL SECURITY`. Request transactions set the tenant with `set_config('app.workspace_id', $1, true)`. That setting is transaction-local, so it is safe behind any pooler. If it is missing, no rows match: the check fails closed.

The claim query and Step transitions must see every Workspace, so there are two database roles:
- `aw_api`: RLS enforced. Used by request handlers, and by Node executors whenever they read tenant data (credentials, the KV store), with the Step's `workspace_id` set.
- `aw_engine`: `BYPASSRLS`. Used only inside the engine's queue and scheduler module.

Neither role owns the tables. Some hosts' default roles bypass RLS (for example Neon's `neon_superuser`), so the app never connects as them. The design doc states that tenant isolation in the scheduling core depends on application code and tests, not on RLS.

RLS stops a tenant reading another tenant's rows, but not referencing them. So every tenant table also has `UNIQUE (workspace_id, id)`, and every foreign key between tenant tables is composite: `(workspace_id, x_id) REFERENCES x (workspace_id, id)`. A CI test inspects `pg_catalog` after migrations and fails the build if a non-allowlisted table is missing `workspace_id NOT NULL`, RLS enabled and forced, a policy, or composite tenant foreign keys. A second test checks that reading as Workspace B returns no rows written by Workspace A, for every tenant table.

> **Hosted plan.** Tenant isolation was needed because strangers would share one public instance. The project now runs locally only ([ADR-0010](0010-local-only-no-deployment.md)); the isolation stays.
