# Spike: FOR UPDATE SKIP LOCKED inside a LATERAL per-Workspace pick (ticket 41)

**Question.** Can the fair claim pick one Step per Workspace, in round-robin order, with
`FOR UPDATE SKIP LOCKED` inside a `LATERAL` subquery, without locking more rows than it returns?

**Setup.** Postgres 17 testcontainer, three Workspaces with four queued Steps each, the `aw_engine`
role. Test: `tests/engine/test_lateral_skip_locked.py`.

## Result

The LATERAL form works, but only in one shape. The shape matters.

- **Naive** (the Workspace `ORDER BY` above the LATERAL join): the planner evaluates the LATERAL for
  every Workspace before it sorts. One Step is locked in every Workspace (3 locked, not 1). Other
  claims skip Steps they could have taken. No double claim results, but the pick is wrong. This is
  the xfail case in the test.
- **Sorted** (the Workspaces sorted in a `MATERIALIZED` CTE, the LATERAL driven lazily in that
  order, `LIMIT 1` above): exactly one Step is locked per pick. Concurrent picks (twelve claimers,
  each in an open transaction that also updates the Step) return twelve distinct Steps.

## Exact shape used

The production claim (`src/autoworkflows/engine/queue.py`, `_CLAIM_SQL`) extends the sorted shape:

```sql
WITH ws AS MATERIALIZED (
  SELECT id, running_steps, max_running_steps, last_claimed_at
  FROM workspaces ORDER BY last_claimed_at NULLS FIRST, id
),
pick AS MATERIALIZED (
  SELECT w.id AS workspace_id, p.id AS step_id, p.prev_status
  FROM ws w
  CROSS JOIN LATERAL (
    SELECT s.id, s.status AS prev_status FROM step_runs s
    WHERE s.workspace_id = w.id
      AND ((s.status IN ('queued','waiting') AND s.available_at <= app_now()
            AND w.running_steps < w.max_running_steps)
        OR (s.status = 'running' AND s.lease_expires_at <= app_now()))
    ORDER BY s.available_at, s.id
    LIMIT 1
    FOR UPDATE OF s SKIP LOCKED
  ) p
  LIMIT 1
),
won AS (                       -- the Workspace row, cap re-checked under its lock
  UPDATE workspaces x SET last_claimed_at = app_now(),
         running_steps = x.running_steps + CASE WHEN pick.prev_status = 'running' THEN 0 ELSE 1 END
  FROM pick WHERE x.id = pick.workspace_id
    AND (pick.prev_status = 'running' OR x.running_steps < x.max_running_steps)
  RETURNING pick.step_id
)
UPDATE step_runs s SET status = 'running', ...  FROM pick JOIN won ON won.step_id = pick.step_id
WHERE s.id = pick.step_id ...
```

## Why it is safe

- The LATERAL `FOR UPDATE OF s SKIP LOCKED` never waits, so a claim holds at most one Step lock and
  never waits on a Step. A Step another claim holds is skipped, so there is no double claim.
- The Workspace row is updated with the cap re-checked in the `WHERE`. Under READ COMMITTED a
  concurrent claim's update makes this one wait, then re-evaluate, so the cap is never passed.
- Lock order for the claim is Step, then Workspace. Transactions that end Steps take Run, then
  Workspace last (see `engine/fairness.py` and `engine-design.md` "Fair scheduling").

## Decisions

- Keep the sorted shape. If the planner ever stops driving the LATERAL lazily (check with EXPLAIN
  after a schema change), the xfail test starts passing to say so: it is `strict`, so the marker
  must come off.
- The per-Workspace index `step_runs (workspace_id, available_at)` WHERE queued or waiting, and
  `(workspace_id, lease_expires_at)` WHERE running, make each probe an index lookup. Without them,
  every Workspace without due work would scan the whole due set.
