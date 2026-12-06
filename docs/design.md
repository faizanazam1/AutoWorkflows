# AutoWorkflows design doc

Status: draft. Most sections are outlines with TODO bodies. Section 9 has the measured runtime numbers so far.

## 1. Problem and Airflow mapping

TODO. Problem statement, and the mapping from Airflow concepts (Workflow Version ≈ DAG, Run ≈ DAG run, Step ≈ task instance, Attempt ≈ try number, trigger rules, XCom, `catchup=False`, `max_active_runs`). See `.scratch/workflow-engine/spec.md`, "Airflow mapping".

## 2. Architecture

TODO. One image, `AW_ROLE` set to `all`, `api` or `worker`. The React SPA is served from the same origin (ADR-0006). Modules and import rules. See `.scratch/workflow-engine/spec.md`, "Architecture and process model".

## 3. Data model

TODO. Tables, RLS with the two roles `aw_api` (RLS enforced) and `aw_engine` (BYPASSRLS) (ADR-0005).

## 4. State machines

TODO. Step and Run statuses and transitions. See `.scratch/workflow-engine/spec.md`, "Step and Run state machines".

## 5. Graph semantics

TODO. Trigger rules (ADR-0003), Loop, Sub-workflow, child versions pinned at publish (ADR-0009).

## 6. Queue and leases

TODO. Postgres as the queue (ADR-0001), lease and claim, fenced completion (ADR-0002), no scheduler singleton (ADR-0004), database clock (ADR-0008).

## 7. Guarantees and where they stop

TODO. Table of guarantee, mechanism, gap and test for each guarantee.

## 8. Tenancy and security

TODO. Workspace isolation through RLS, SSRF guard, credentials, rate limits. Deployment context from ADR-0010.

## 9. Measured limits

Planned values come from the spec. Measured values are recorded from runs of the app. Railway numbers are still to be measured, because the Railway deploy has not happened yet.

| Metric | Planned | Measured |
|---|---|---|
| App idle RSS (`AW_ROLE=all`, no traffic) | Whole app within about 500 MB (spec, user story 101). Watchdog warns above 250 MB (`RSS_WARN_MB`). | TBD (needs Railway deploy). Local, idle: 86.5 MB (Linux, Python 3.12, uvicorn, one process, Postgres 17 container with the production flags). |
| App loaded RSS (under light load) | Same as above. | TBD (needs Railway deploy). Local, after 3,000 `GET /api/v1/health` requests at concurrency 20: 86.6 MB. This is the health endpoint only, not a workflow load. |
| Postgres RSS (Railway service) | No figure in the spec. It shares the roughly 500 MB Railway budget with the app. Production settings: `max_connections=20`, `shared_buffers=64MB`, `work_mem=2MB`. | TBD (needs Railway deploy). Local container memory (`docker stats`, Postgres 17 with the production flags): 27.7 MiB idle, 36.4 MiB after the same load as above. |

Notes on the measurements:

- The local numbers come from a developer machine. They show the trend and confirm the watchdog wiring. They do not confirm the Railway budget.
- App RSS is the process `VmRSS` from `/proc/self/status`. Postgres figures are container memory from `docker stats`, which includes more than the Postgres process. The Railway Metrics tab reports container memory per service.
- How to measure on Railway, and the steps to take, are in `docs/deploy.md`, "Measuring memory".

## 10. Trade-offs, linking the ADRs

TODO. Link each trade-off to its ADR in `docs/adr/`: ADR-0001 through ADR-0010.

## 11. What changes at 100× scale

TODO. Which parts of the single-process production budget stop working first (connection pool, LISTEN connection, the single-process worker) and what replaces them.
