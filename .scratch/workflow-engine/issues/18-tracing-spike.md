# 18: Tracing spike

**What to build:** Proves the tracing model for Runs that can last days: trace id = Run id, one span per Attempt, and a root span with a derived id emitted when the Run finishes.

**Blocked by:** 13 (Engine tracer bullet)

**Status:** ready-for-agent

- [ ] A custom OTel IdGenerator makes the trace id equal the Run id
- [ ] Each Attempt is exported as a span whose parent is the derived root span id
- [ ] The Root Run's span is emitted at finalize with explicit start and end times
- [ ] An in-memory exporter test shows a complete, correctly parented trace for a multi-Step Run
- [ ] Findings are written up; if the approach doesn't work, the alternative is recorded as an ADR
