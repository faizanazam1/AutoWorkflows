# 52: Loop Node

**What to build:** Authors process a list in parallel with a concurrency limit, collecting results in order.

**Blocked by:** 51 (Sub-workflow Node and Child Runs)

**Status:** resolved

- [x] The items Expression must return an array of ≤ 100 items and ≤ 256 KB, otherwise the Step fails fatally (no truncation)
- [x] At most K children run at once (default 5, max 20); each finishing child inserts the next Child Run
- [x] `collect: true` outputs an ordered list of `{item_index, ok, output | error}`; `collect: false` outputs `{total, succeeded, failed}`
- [x] `continue` (the default) succeeds and reports failures; `fail_fast` fails on the first Unhandled failure in a child and cancels the rest
- [x] A Replay downstream of a Loop re-executes its children with the same Lineage keys

## Comments

- Lead: no new columns. Progress lives in Child Runs (`parent_step_id`, `item_index`) and the Step's state; the Loop Step stays `waiting` until its last child is done. Refills run as a `loop_refill` Job per finished child, which takes the parent Run lock and counts open children, so K is never exceeded.
- Lead: every Child Run's lineage is now `uuid5(parent lineage, item_index)`, Sub-workflow children included (they used their own id), so a Replay reproduces the same Lineage keys.
- `fail_fast` cancels only that Step's open children via `cancel_run` Jobs (ticket 53) and starts no more. A refused child creation fails the Step `child_refused`.
