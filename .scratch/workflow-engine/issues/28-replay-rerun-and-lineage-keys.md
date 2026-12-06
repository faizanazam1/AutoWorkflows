# 28: Replay, Re-run and Lineage keys

**What to build:** Authors Replay a failed Run from the failed Step, reusing upstream outputs, or Re-run it on the current version. Idempotency keys survive Replay.

**Blocked by:** 21 (Error edges and the Dead-letter queue view), 23 (Retries and error classification)

**Status:** resolved

- [x] Replay creates a new Run on the original Workflow Version, with `replay_of_run_id` and the same `lineage_id`
- [x] Steps not downstream of the replay point are copied as `succeeded`, with their outputs, Edge states and `reused_from_step_id`, and don't execute
- [x] Re-run creates a fresh Run on the current active version with the original payload, in a new Lineage
- [x] Outbound keys are `lineage_id:node_key`; the HTTP Node sends them as `Idempotency-Key`, and they're the same across Attempts and Replays
- [x] A replayed Run leaves the Dead-letter queue view
- [x] Replay and Re-run write audit entries

## Comments

- Reused Steps keep their original status (succeeded, skipped, or handled failure) so downstream Edge states stay correct. Replay allowed for failed and cancelled Runs; Re-run for any finished Run. `runs.replay_points` added in 0021. Untested: handled-failure reuse, replay after cancel, instant-finish replay admitted from the queue.
