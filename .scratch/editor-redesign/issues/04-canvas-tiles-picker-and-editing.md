# 04: Canvas tiles, node picker and editing power

**What to build:** Building a graph feels like n8n. Nodes are compact icon tiles, a "+" on ports and Edges opens a searchable picker that connects the new Node for you, and the editor has undo, copy and paste, tidy layout and a minimap.

**Blocked by:** 01 (Local mode backend and the new API), 03 (Frontend foundation and the editor skeleton)

**Status:** ready-for-agent

**Wave:** 2 (runs in parallel with 05, 06 and 07)

Read `ticket-rules.md`, `spec.md` and `frontend/src/editor/SEAMS.md` first.

## Write set

- **Owns:** `frontend/src/editor/canvas/`, `frontend/src/editor/picker/` (new), `frontend/src/editor/history/` (new, keyboard bindings and clipboard), and the pure graph helpers and their tests in `frontend/src/editor/` (`graph`, `rename`, `ancestors` and similar) where a canvas change needs one.
- **Shared files** (edit only your lines): the `draftNode` entry of the node-type registry, and the node visuals map (add categories and icons you need).
- **Must not touch:** `frontend/src/editor/panel/`, `frontend/src/editor/runview/`, `frontend/src/editor/forms/`, trigger card code, `frontend/src/pages/`, the route table, the query modules.

## Seams

- The canvas slot renders React Flow nodes of kinds in the registry. You own `draftNode`. Ticket 05 owns `triggerCard`: do not special-case it, just render whatever the registry gives you, and make Edges accept a Trigger card as a source with no `from` Node.
- The tile draws the status prop defined by the skeleton (ticket 06 sets it). Draw every status value; use a visible, accessible treatment that is not colour alone.
- Selection and the "open the panel" action go through the draft store. You emit "node opened" on double-click; ticket 05 shows the panel.

## Acceptance criteria

- [ ] Nodes are compact tiles: a rounded icon tile in the colour of its category, the Node's name underneath, and its type as a muted subtitle. Condition shows labelled `true` and `false` ports, Approval shows `approved` and `rejected`. Ports are labelled and well spaced.
- [ ] The `error` port is a small red handle, shown on hover or selection or when it already has an Edge.
- [ ] A "+" appears on every output port that has no Edge, on every Edge (insert between), and on an empty canvas. Each opens the picker drawer with a search box, categories Flow, Data, Network, Communication and Wait, an icon, name and one-line description per Node type. The list comes from the server's Node types, so a new type appears automatically.
- [ ] Choosing a Node type adds it and connects it to the port or Edge the "+" came from, and selects it. Inserting on an Edge splits it into two correctly. The "+" on an `error` port is the "continue on error" shortcut.
- [ ] The old Node type dropdown and "Add node" button are gone.
- [ ] Dragging from a port onto empty canvas opens the picker at that position and connects the result.
- [ ] Undo and redo work for add, delete, move, connect, disconnect, rename and config edits, with the standard keyboard shortcuts, and a grouped drag counts as one step.
- [ ] Copy, cut, paste and duplicate work for a selection of Nodes and the Edges between them, with fresh Node keys and Templates referring to copied Nodes rewritten. Pasting into another Workflow's editor works, and Templates that point at Nodes that were not copied are kept and flagged by validation.
- [ ] "Tidy up" lays the graph out left to right without overlapping tiles. A minimap and snap-to-grid exist, and a shortcut cheat sheet opens from a button and from `?`.
- [ ] Validation problems from the server highlight the right tiles and Edges, and clicking a problem selects its Node.
- [ ] Autosave behaviour is unchanged: the save state shows in the top bar, and leaving the editor flushes pending changes.
- [ ] Behaviour tests cover: adding from "+" on a port, inserting on an Edge, the error-port shortcut, undo and redo of a delete, copy and paste with renamed keys, and keyboard shortcuts. Screenshots (dark and light) of a graph with a Condition, a Loop and an error path are attached.
- [ ] All frontend checks in `ticket-rules.md` pass.
