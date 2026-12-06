# 14: Run events and live SSE

**What to build:** Authors watch a Run live. Every status change and log line is a Run event in one append-only table, which is both the timeline and the SSE source.

**Blocked by:** 13 (Engine tracer bullet)

**Status:** resolved

- [x] `run_events` records `run_status`, `step_status` and `log` entries; logs are capped at 200 lines per Attempt and 2 KB per line
- [x] A Run's timeline API returns events in order, with cursor pagination
- [x] The SSE endpoint streams events with `id` set to the event id, resumes from `Last-Event-ID`, sends `: ping` every 15 s, closes itself after 4 minutes, and sends `end` when the Run finishes
- [x] The API process LISTENs on one connection and fans notifications out to subscribers
- [x] At most 5 open streams per Workspace

## Comments

- Implemented. Event ids are a per-Run `seq` bumped under the Run row lock, so SSE resume by Last-Event-ID is commit-ordered. The Step `running` event is written in begin_attempt (Run lock first) so claims never take the Run lock (avoids a claim/cancel deadlock). Known: in-process multi-stream SSE tests are unreliable under uvicorn-in-thread, so the 6-stream cap is tested by reserving slots; logs of a later-fenced Attempt are still written.
