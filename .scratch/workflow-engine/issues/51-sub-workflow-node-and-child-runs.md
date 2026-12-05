# 51: Sub-workflow Node and Child Runs

**What to build:** Authors reuse a Workflow inside another as a Body Workflow, run as a Child Run (ADR-0009).

**Blocked by:** 48 (Suspend and resume, and the Delay Node), 29 (Error workflow), 37 (Quotas)

**Status:** ready-for-agent

- [ ] Publishing the parent pins each referenced Body Workflow to its active version; reference cycles and depth > 3 are rejected; references to archived Workflows are rejected
- [ ] The Sub-workflow Step creates one Child Run with payload `{item, index, input}` and suspends; the child's finish resumes it with `children_done`
- [ ] Workflows have an optional output Expression, which becomes the Sub-workflow Step's output
- [ ] Lock order is always child → parent
- [ ] Child Runs ignore the body's concurrency cap, count toward Steps per day (not Runs per day), and have a deadline of the earlier of the body's timeout and the parent's deadline
- [ ] Only Root Runs fire the Error workflow
