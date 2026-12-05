# 20: Condition Node

**What to build:** Authors branch with a Condition Node, and branches that merge again continue after whichever branch ran.

**Blocked by:** 19 (Edge states and trigger rules), 15 (Transform Node)

**Status:** ready-for-agent

- [ ] The Condition Node evaluates an Expression and emits `true` or `false`
- [ ] Nodes on the branch not taken are Skipped
- [ ] In the diamond Condition → A / B → merge, the merge runs under the default trigger rule, and `steps.a.output ?? steps.b.output` resolves to whichever branch ran
