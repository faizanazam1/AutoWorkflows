# JSONata is the expression language for templates and transforms

Templates (`{{ … }}`), Conditions and the Transform Node all use JSONata: `jsonata-python` (0.7.2 or later) on the backend and the reference `jsonata` JS library for editor previews. We chose it over CEL because the Transform Node needs real data reshaping (constructing objects, grouping, reducing, formatting), and CEL's `map`/`filter` macros are too weak for that. JMESPath was ruled out: its Python community edition is stale and has no guardrails.

Consequences:
- JSONata can recurse, so every evaluation sets `stack=200`, `timeout=200ms` and `sequence=10_000`, and uses RE2 for regex.
- Evaluation runs in a thread pool so it can't block the event loop. A thread can't be killed, so the library guardrails are the only bound.
- The Python port is effectively single-maintainer. A shared golden-test corpus runs through both libraries in CI. Only features both support are allowed: no `«…»` template strings.
- All evaluation goes through one `Expressions` interface, so the library can be swapped later.
