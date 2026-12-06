# 51: Sub-workflow Node and Child Runs

**What to build:** Authors reuse a Workflow inside another as a Body Workflow, run as a Child Run (ADR-0009).

**Blocked by:** 48 (Suspend and resume, and the Delay Node), 29 (Error workflow), 37 (Quotas)

**Status:** resolved

- [x] Publishing the parent pins each referenced Body Workflow to its active version; reference cycles and depth > 3 are rejected; references to archived Workflows are rejected
- [x] The Sub-workflow Step creates one Child Run with payload `{item, index, input}` and suspends; the child's finish resumes it with `children_done`
- [x] Workflows have an optional output Expression, which becomes the Sub-workflow Step's output
- [x] Lock order is always child → parent
- [x] Child Runs ignore the body's concurrency cap, count toward Steps per day (not Runs per day), and have a deadline of the earlier of the body's timeout and the parent's deadline
- [x] Only Root Runs fire the Error workflow

## Comments

- Lead: depth counts from the Root Run (depth 0); bodies may nest up to level 3. Cancelling a parent does not cascade to its Child Runs yet; that is ticket 53.
- Lead (code review): a Workflow output Expression that fails to evaluate fails the Run with `failure_reason = output_failed`, a deliberate exception to "a Run fails iff a Step has an Unhandled failure": a parent must not receive a silent null.
