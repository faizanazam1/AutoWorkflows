# 20: Condition Node

**What to build:** Authors branch with a Condition Node, and branches that merge again continue after whichever branch ran.

**Blocked by:** 19 (Edge states and trigger rules), 15 (Transform Node)

**Status:** resolved

- [x] The Condition Node evaluates an Expression and emits `true` or `false`
- [x] Nodes on the branch not taken are Skipped
- [x] In the diamond Condition → A / B → merge, the merge runs under the default trigger rule, and `steps.a.output ?? steps.b.output` resolves to whichever branch ran

- Lead decision (`??` vs null): a Step that never ran reads as `{"output": null}` (story 34), and per the spec's own guidance `??` defaults a *missing* value while `?:` defaults a *null* one. So the diamond merge is written `steps.a.output ?: steps.b.output`; the criterion's `??` form returns null on the false branch by design. Tests cover the `?:` and ternary forms on both branches.
