# 18: Tracing spike

**What to build:** Proves the tracing model for Runs that can last days: trace id = Run id, one span per Attempt, and a root span with a derived id emitted when the Run finishes.

**Blocked by:** 13 (Engine tracer bullet)

**Status:** resolved

- [x] A custom OTel IdGenerator makes the trace id equal the Run id
- [x] Each Attempt is exported as a span whose parent is the derived root span id
- [x] The Root Run's span is emitted at finalize with explicit start and end times
- [x] An in-memory exporter test shows a complete, correctly parented trace for a multi-Step Run
- [x] Findings are written up; if the approach doesn't work, the alternative is recorded as an ADR

## Comments

- Approach works (findings in `docs/agents/tracing-spike.md`, no ADR). Trace id comes from a synthetic remote parent built from the Run id; a contextvar-driven IdGenerator forces only the root span's ids. Tracing is off unless a provider is injected; ticket 56 wires it in production. Limits: attempts that never complete (crash, lease expiry) emit no span — ticket 24 should emit them; child Runs are not joined.
