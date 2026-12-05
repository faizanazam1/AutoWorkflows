# 44: Generated config forms and the Template widget

**What to build:** Every Node type gets a config form with no hand-written frontend code. Template fields help authors wire data.

**Blocked by:** 43 (Visual editor canvas), 17 (Cross-language expression corpus), 32 (Credentials: encryption, binding, redaction)

**Status:** ready-for-agent

- [ ] Forms are generated from each Node type's JSON Schema with react-jsonschema-form
- [ ] The Template widget autocompletes `steps.*` from ancestor Nodes and previews the result with the JS JSONata library; it warns about `&` on nullable values
- [ ] Credential fields use a credential picker
- [ ] A "continue on error" action draws the Error edge
- [ ] Adding a new Node type needs no frontend changes (demonstrated with one type)
