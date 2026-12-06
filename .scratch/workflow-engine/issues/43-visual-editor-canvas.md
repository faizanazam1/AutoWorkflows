# 43: Visual editor canvas

**What to build:** Authors build Workflows visually.

**Blocked by:** 42 (Frontend shell and auth screens), 12 (Publish, versions, enable, archive and rollback)

**Status:** resolved

- [x] The React Flow canvas places Nodes and draws Edges from named ports
- [x] Edits autosave to the Draft
- [x] Publish from the editor; validation errors highlight the right Nodes and Edges
- [x] Renaming a Node key rewrites every Template reference to it

## Comments

- Positions in the node's existing `ui` field; `GET /api/v1/node-types` added. Lead decision: Drafts save even when invalid (story 15) and responses carry `draft_issues`; only size, node quota and non-object drafts are refused. Publish and Run creation still validate. Config forms are ticket 44.
