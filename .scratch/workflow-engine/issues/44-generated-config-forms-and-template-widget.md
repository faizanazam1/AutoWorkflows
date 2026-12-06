# 44: Generated config forms and the Template widget

**What to build:** Every Node type gets a config form with no hand-written frontend code. Template fields help authors wire data.

**Blocked by:** 43 (Visual editor canvas), 17 (Cross-language expression corpus), 32 (Credentials: encryption, binding, redaction)

**Status:** resolved

- [x] Forms are generated from each Node type's JSON Schema with react-jsonschema-form
- [x] The Template widget autocompletes `steps.*` from ancestor Nodes and previews the result with the JS JSONata library; it warns about `&` on nullable values
- [x] Credential fields use a credential picker
- [x] A "continue on error" action draws the Error edge
- [x] Adding a new Node type needs no frontend changes (demonstrated with one type)

## Comments

- Widgets are picked from `x-aw-widget` markers on each config field (`template_field`, `expression_field`, `credential_field` in `nodes/sdk.py`), served by `GET /node-types`. Marked today: Transform and Condition `expression`, HTTP `url`, `select`, `credential_id` (kinds bearer, header, basic, query), Email `subject` and `body`. No frontend code reads a Node type name; the only type names in the frontend are in tests and the schema fixture.
- Deviation: HTTP `headers` values and `body` are not marked as Templates yet, so they get plain fields.
- Forms use `@rjsf/core` v5 with the ajv8 validator. rjsf fills schema defaults on open with no field id, so the form reports only user edits (a click on a Node saves nothing).
- Optional `T | None` fields are collapsed to `T` before rendering, so the credential picker is not behind a type selector.
- Template autocomplete offers `steps.<key>.output` for ancestors (computed from the Draft edges) and `trigger`, only inside an open `{{`. The preview runs the JS JSONata library on `{trigger: {}, steps: {<ancestor>: {output: null}}}`. Undefined is shown as "undefined" and fatal at run.
- The `&` check is static: it warns when a placeholder or Expression joins a `steps.`/`trigger.` reference with `&` and has no `?:` or `??`. It applies to Expression fields too.
- "Continue on error" adds a node of the type chosen in the toolbar and an Edge from the source's `error` port to it. It is disabled once the Node already has an error Edge.
- Credential picker lists the first page of `GET /credentials` only.
- Bundle size warning from Vite is new (rjsf).
