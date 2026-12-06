# JSONata is the expression language for templates and transforms

Templates (`{{ … }}`), Conditions and the Transform Node all use JSONata: `jsonata-python` (0.7.2 or later) on the backend and the reference `jsonata` JS library for editor previews. We chose it over CEL because the Transform Node needs real data reshaping (constructing objects, grouping, reducing, formatting), and CEL's `map`/`filter` macros are too weak for that. JMESPath was ruled out: its Python community edition is stale and has no guardrails.

Consequences:
- JSONata can recurse, so every evaluation sets `stack=200`, `timeout=200ms` and `sequence=10_000`, and uses RE2 for regex.
- Evaluation runs in a thread pool so it can't block the event loop. A thread can't be killed, so the library guardrails are the only bound.
- The Python port is effectively single-maintainer. A shared golden-test corpus runs through both libraries in CI. Only features both support are allowed: no `«…»` template strings.
- All evaluation goes through one `Expressions` interface, so the library can be swapped later.

## Known divergences (recorded with ticket 17)

The shared corpus (`tests/corpus/expressions.json`) must agree exactly in both libraries; CI fails otherwise. Nine edge cases where jsonata-python 0.7.2 and jsonata-js 2.3.1 disagree are kept in `tests/corpus/known_divergences.json`, with each library's behaviour pinned on its own side, so a change in either library is still caught. They are: string ordering of astral-plane characters (UTF-16 code units vs code points), object key order for integer-like keys (`$keys`, `$string`), lenient vs strict `$number` parsing (`"+5"`, `" 12 "`), float summation order in `$sum`, `$replace` with a zero-length match, `$sort` with an inconsistent boolean comparator, and division by zero inside an expression (error vs `Infinity`). The engine (Python) is authoritative: editor previews can differ from a Run only in these cases. Authors should avoid relying on them; none is needed by the sample Workflows.
