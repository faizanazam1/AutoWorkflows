# 10: Workflow Drafts and graph validation

**What to build:** Workflow authors create Workflows and save Drafts as graph JSON through the API. Every save is validated, and all errors come back together, each pointing at the Node or Edge at fault.

**Blocked by:** 04 (Workspaces with RLS and tenant guards)

**Status:** resolved

- [x] Workflow CRUD (name, Draft graph) under `/api/v1`, with cursor pagination
- [x] The graph JSON shape follows the spec (`schema_version`, `nodes[]` with key, type and config; `edges[]` with from, port, to)
- [x] Validation rules 1–6 and 9 run on save: Node count, key pattern and uniqueness, known type with valid config, valid Edge ports, no duplicates or self-loops, acyclic, size ≤ 512 KB
- [x] Errors are returned together as `[{node_key?, edge_id?, path, code, message}]` in an RFC 9457 problem+json body
- [x] Every API error uses problem+json with a `code` field

## Comments

- Implemented. Invalid Drafts are rejected (422 `graph_invalid`, nothing saved); a new Workflow starts with an empty, unvalidated Draft. Rules 7 and 8 have extension points in `domain/validation.py`. Node SDK declarations and registry live in `nodes/`.
