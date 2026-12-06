# 15: Transform Node

**What to build:** Authors reshape data with a JSONata Transform Node whose output feeds later Nodes.

**Blocked by:** 13 (Engine tracer bullet), 11 (Expressions and Templates)

**Status:** resolved

- [x] The Transform Node evaluates its Expression over `trigger` and `steps` and completes with the result
- [x] The resolved input is stored on the Step
- [x] An output over 256 KB fails fatally with `output_too_large`
- [x] An Expression error fails fatally with a clear message
- [x] A two-Node linear Workflow passes data from the first Transform to the second through `steps.<key>.output`

## Comments

- Implemented. Templates resolve before the Attempt's begin transaction; template/config/expression errors are fatal. Output limit 256 KB applies to every Node type. Runtime config errors use `invalid_config` (same code as save-time validation).
