# 03: Test harness and database clock

**What to build:** Groundwork for seam A. Every test gets a cloned database with the real `aw_api` and `aw_engine` roles. Time comes only from the database through `app_now()` (ADR-0008), and tests move it with `advance_time()`. A lint check stops `now()` from creeping into queries.

**Blocked by:** 01 (Dev skeleton and CI)

**Status:** ready-for-agent

- [ ] Each integration test gets its own database cloned from a migrated template (about 100 ms)
- [ ] Migrations create the `aw_api` (RLS enforced) and `aw_engine` (BYPASSRLS) roles; neither owns the tables
- [ ] `app_now()` returns `clock_timestamp()` unless `app.fake_now` is set on the connection
- [ ] The harness exposes `advance_time()`, and a test proves time moves only when asked
- [ ] A CI lint rejects `now()` and `CURRENT_TIMESTAMP` in application SQL
