# 17: Cross-language expression corpus

**What to build:** One golden corpus of expression cases proves that the Python and JS JSONata libraries agree, so editor previews match what the engine does.

**Blocked by:** 11 (Expressions and Templates), 01 (Dev skeleton and CI)

**Status:** resolved

- [x] A single corpus file holds `(expression, input, expected output or error)` cases, including `??`, `?:`, the `&` + null behaviour, missing paths and the guardrail errors
- [x] The Python suite runs the corpus through the `Expressions` interface
- [x] A JS test runner in the frontend runs the same corpus through the reference `jsonata` library
- [x] CI fails on any divergence, and on `«…»` template strings anywhere in the corpus

## Comments

- Implemented. 105 shared cases must agree; 9 genuine library divergences are pinned per side in `tests/corpus/known_divergences.json` and documented in ADR-0007.
