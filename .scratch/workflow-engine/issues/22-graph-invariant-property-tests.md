# 22: Graph invariant property tests

**What to build:** Hypothesis generates random DAGs with random scripted Step outcomes, and proves the engine's invariants through seam A.

**Blocked by:** 19 (Edge states and trigger rules), 21 (Error edges and the Dead-letter queue view)

**Status:** resolved

- [x] The generator produces random acyclic graphs with random trigger rules, Error edges and scripted outcomes
- [x] Every Step reaches a terminal status, and the Run finalizes exactly once
- [x] No Step is both Skipped and executed
- [x] The Run's status matches the Unhandled-failure rule
- [x] The suite runs in CI within a bounded number of examples

## Comments

- Hypothesis, 25 derandomized examples, each on its own cloned DB, with an independent oracle in the test file. No engine bugs found. Not mutation-tested.
