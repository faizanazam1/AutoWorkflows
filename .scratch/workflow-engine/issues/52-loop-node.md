# 52: Loop Node

**What to build:** Authors process a list in parallel with a concurrency limit, collecting results in order.

**Blocked by:** 51 (Sub-workflow Node and Child Runs)

**Status:** ready-for-agent

- [ ] The items Expression must return an array of ≤ 100 items and ≤ 256 KB, otherwise the Step fails fatally (no truncation)
- [ ] At most K children run at once (default 5, max 20); each finishing child inserts the next Child Run
- [ ] `collect: true` outputs an ordered list of `{item_index, ok, output | error}`; `collect: false` outputs `{total, succeeded, failed}`
- [ ] `continue` (the default) succeeds and reports failures; `fail_fast` fails on the first Unhandled failure in a child and cancels the rest
- [ ] A Replay downstream of a Loop re-executes its children with the same Lineage keys
