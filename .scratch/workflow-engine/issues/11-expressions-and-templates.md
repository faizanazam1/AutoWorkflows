# 11: Expressions and Templates

**What to build:** JSONata Expressions and `{{ }}` Templates become part of Node config (ADR-0007). They're parsed when the Draft is saved, may reference only ancestor Steps, and follow the agreed Template rules when resolved.

**Blocked by:** 10 (Workflow Drafts and graph validation)

**Status:** ready-for-agent

- [ ] Every evaluation goes through one `Expressions` interface, using `jsonata-python` ≥ 0.7.2 with `stack 200`, `timeout 200 ms`, `sequence 10000` and RE2
- [ ] Evaluation runs in a bounded thread pool, never on the event loop
- [ ] Validation rule 7 runs on save: every Template parses, and it references only `trigger.*` or the `steps.<key>` of an ancestor Node
- [ ] Template resolution: a whole-field Template keeps its JSON type (undefined becomes null); interpolation stringifies values (null becomes empty) and an undefined value raises `template_undefined` naming the path
- [ ] A reference to a Step that didn't run evaluates to null
