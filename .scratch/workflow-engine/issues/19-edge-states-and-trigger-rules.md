# 19: Edge states and trigger rules

**What to build:** Parallel branches and merges work. When a Step finishes it emits a port; its outgoing Edges become fired, skipped or upstream_failed; and each target's trigger rule decides what happens to it (ADR-0003).

**Blocked by:** 13 (Engine tracer bullet)

**Status:** resolved

- [x] Nodes have ports (`main`, plus an implicit `error`); `Complete` names the emitted port
- [x] Edge states are stored on the target Step, and `pending_deps` reaches 0 exactly once per target
- [x] The trigger rules `none_failed_min_one_success` (default), `all_success`, `all_done` and `one_success` decide between queued, Skipped and Upstream failed, and that result spreads the same way
- [x] A Run fails if and only if a Step has an Unhandled failure; independent branches still finish
- [x] A merge after 20 parallel branches runs exactly once

## Comments

- Verified through 32 seam-A tests (all trigger-rule × edge-state combos, spreads, independent branches, 20-branch merge under concurrent drains ×10). No engine bugs found.
