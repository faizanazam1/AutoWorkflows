# 19: Edge states and trigger rules

**What to build:** Parallel branches and merges work. When a Step finishes it emits a port; its outgoing Edges become fired, skipped or upstream_failed; and each target's trigger rule decides what happens to it (ADR-0003).

**Blocked by:** 13 (Engine tracer bullet)

**Status:** ready-for-agent

- [ ] Nodes have ports (`main`, plus an implicit `error`); `Complete` names the emitted port
- [ ] Edge states are stored on the target Step, and `pending_deps` reaches 0 exactly once per target
- [ ] The trigger rules `none_failed_min_one_success` (default), `all_success`, `all_done` and `one_success` decide between queued, Skipped and Upstream failed, and that result spreads the same way
- [ ] A Run fails if and only if a Step has an Unhandled failure; independent branches still finish
- [ ] A merge after 20 parallel branches runs exactly once
