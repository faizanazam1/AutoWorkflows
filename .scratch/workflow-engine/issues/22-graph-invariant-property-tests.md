# 22: Graph invariant property tests

**What to build:** Hypothesis generates random DAGs with random scripted Step outcomes, and proves the engine's invariants through seam A.

**Blocked by:** 19 (Edge states and trigger rules), 21 (Error edges and the Dead-letter queue view)

**Status:** ready-for-agent

- [ ] The generator produces random acyclic graphs with random trigger rules, Error edges and scripted outcomes
- [ ] Every Step reaches a terminal status, and the Run finalizes exactly once
- [ ] No Step is both Skipped and executed
- [ ] The Run's status matches the Unhandled-failure rule
- [ ] The suite runs in CI within a bounded number of examples
