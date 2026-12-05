# 14: Run events and live SSE

**What to build:** Authors watch a Run live. Every status change and log line is a Run event in one append-only table, which is both the timeline and the SSE source.

**Blocked by:** 13 (Engine tracer bullet)

**Status:** ready-for-agent

- [ ] `run_events` records `run_status`, `step_status` and `log` entries; logs are capped at 200 lines per Attempt and 2 KB per line
- [ ] A Run's timeline API returns events in order, with cursor pagination
- [ ] The SSE endpoint streams events with `id` set to the event id, resumes from `Last-Event-ID`, sends `: ping` every 15 s, closes itself after 4 minutes, and sends `end` when the Run finishes
- [ ] The API process LISTENs on one connection and fans notifications out to subscribers
- [ ] At most 5 open streams per Workspace
