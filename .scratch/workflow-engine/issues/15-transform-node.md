# 15: Transform Node

**What to build:** Authors reshape data with a JSONata Transform Node whose output feeds later Nodes.

**Blocked by:** 13 (Engine tracer bullet), 11 (Expressions and Templates)

**Status:** ready-for-agent

- [ ] The Transform Node evaluates its Expression over `trigger` and `steps` and completes with the result
- [ ] The resolved input is stored on the Step
- [ ] An output over 256 KB fails fatally with `output_too_large`
- [ ] An Expression error fails fatally with a clear message
- [ ] A two-Node linear Workflow passes data from the first Transform to the second through `steps.<key>.output`
