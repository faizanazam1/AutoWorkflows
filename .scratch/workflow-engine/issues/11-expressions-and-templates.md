# 11: Expressions and Templates

**What to build:** JSONata Expressions and `{{ }}` Templates become part of Node config (ADR-0007). They're parsed when the Draft is saved, may reference only ancestor Steps, and follow the agreed Template rules when resolved.

**Blocked by:** 10 (Workflow Drafts and graph validation)

**Status:** resolved

- [x] Every evaluation goes through one `Expressions` interface, using `jsonata-python` ≥ 0.7.2 with `stack 200`, `timeout 200 ms`, `sequence 10000` and RE2
- [x] Evaluation runs in a bounded thread pool, never on the event loop
- [x] Validation rule 7 runs on save: every Template parses, and it references only `trigger.*` or the `steps.<key>` of an ancestor Node
- [x] Template resolution: a whole-field Template keeps its JSON type (undefined becomes null); interpolation stringifies values (null becomes empty) and an undefined value raises `template_undefined` naming the path
- [x] A reference to a Step that didn't run evaluates to null

## Comments

- Implemented. jsonata-python 0.7.2: stack and sequence limits enforced; Timebox timeout enforced by building a fresh Jsonata per evaluation inside the pool thread (checked per node, not inside a single native call), plus a 1 s asyncio backstop. RE2 is plugged in as the regex engine. Rule 7 is AST-based.
