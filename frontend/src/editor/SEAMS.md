# Editor seams

The contract between the editor skeleton (ticket 03) and the tickets that fill it in parallel:
04 (canvas, picker, history), 05 (panel, forms, triggers, credentials, settings), 06 (run views),
07 (home, Versions). Read this before you write code. **Replace the body of your own files; do not
edit a file another ticket owns.** If a seam is missing something, record it under "Needs from
another ticket" in your report instead of editing the skeleton.

Styling: Tailwind v4 utilities with the design tokens in `src/index.css` (`bg-card`,
`text-muted-foreground`, `border-border`, `bg-primary`, `text-success`, ...), the primitives in
`src/components/ui/`, Lucide icons. Both themes come from the tokens, so never hard-code a colour
except a Node category colour (from `nodeVisuals.ts`).

## Layout

```
src/
  components/ui/      primitives: button, input (Input/Textarea/Label), select, native-select,
                      switch, dialog, sheet (slide-over), tabs, tooltip (+ Hint), popover,
                      command (palette), toast (toast.success(...)), badge, card, empty-state
  components/         page.tsx (Page, PageHeader, ErrorNote, LoadingNote, DataTable),
                      StatusBadge.tsx, ThemeToggle.tsx
  api/queries/        one module per area (below)
  editor/
    Editor.tsx            provider + skeleton, mounted by pages/WorkflowEditorPage.tsx
    EditorSkeleton.tsx    the layout: top bar, banners, three slots   (skeleton, do not edit)
    TopBar.tsx            back, name, save state, undo/redo, Versions, Publish (skeleton)
    ProblemsBar.tsx, BodyUpdatesBanner.tsx                           (skeleton)
    registry.ts           canvas node kinds (shared: one line each)
    seams.ts              shared types: RunOverlay, LastRunStep, EditorViewState
    nodeStatus.ts         NodeStatus and its labels/icons/tones
    nodeVisuals.ts        Node type -> icon, category, colour; Trigger kind -> icon
    draftSaver.ts         autosave (unchanged)
    graph.ts, rename.ts, ancestors.ts   pure helpers (ticket 04 may extend)
    store/                DraftStore + EditorProvider + hooks      (skeleton)
    canvas/   CanvasSlot.tsx, DraftNodeTile.tsx, canvas.css        ticket 04
    picker/   (.gitkeep only)                                            ticket 04 creates files here
    history/  EditorShortcuts.tsx                                  ticket 04
    panel/    PanelSlot.tsx                                        ticket 05
    forms/    ConfigForm, widgets, schema, autocomplete, forms.css ticket 05
    triggers/ TriggerCard.tsx                                      ticket 05
    runview/  RunOverlaySlot.tsx, RunControls.tsx, lastRun.ts,
              TestRunPanel.tsx                                     ticket 06
  credentials/            (.gitkeep only)                                ticket 05 creates files here
  home/                   (.gitkeep only)                                ticket 07 creates files here
  pages/    WorkflowsPage (07), WorkflowVersionsPage (07), RunsPage/RunPage/DeadLetterPage/
            ApprovalsPage (06), CredentialsPage/SettingsPage (05, currently stubs)
```

## 1. The skeleton and its slots

`EditorSkeleton` renders, inside `EditorProvider`:

| Slot / mount point | File (replace its body)                                 | Owner | How it is placed                                                                                                                                               |
| ------------------ | ------------------------------------------------------- | ----- | -------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| canvas             | `canvas/CanvasSlot.tsx`, export `CanvasSlot`            | 04    | fills the area left of the panel                                                                                                                               |
| panel              | `panel/PanelSlot.tsx`, export `PanelSlot`               | 05    | right-hand sibling of the canvas. It decides its own presentation: the stand-in is a fixed-width column; a slide-over uses `Sheet` (portal) and takes no space |
| run overlay        | `runview/RunOverlaySlot.tsx`, export `RunOverlaySlot`   | 06    | inside a full-size layer above the canvas with `pointer-events: none`. Give each control `pointer-events-auto`                                                 |
| run controls       | `runview/RunControls.tsx`, export `RunControls`         | 06    | in the top bar's centre (Test workflow button, Runs tab)                                                                                                       |
| shortcuts          | `history/EditorShortcuts.tsx`, export `EditorShortcuts` | 04    | mounted once, renders nothing: bind keys and the clipboard here                                                                                                |

All slot components take **no props**. They get everything from `useEditor()` and the hooks below.
Slots carry `data-slot="canvas" | "panel" | "run-overlay" | "top-bar"` for tests and e2e.

The placeholder canvas already does the whole editing job through the store (draw, add, move,
connect, delete, select, double-click opens a Node) and has a plain "Add node" control (type
dropdown + button) that ticket 04's "+" and picker replace. The placeholder panel is an inspector
for the selected Node (rename key, config form, continue on error, delete) that ticket 05's panel
replaces. The placeholder run overlay is the old Test Run panel.

## 2. The draft store (`store/`)

One store per open Workflow, created by `EditorProvider`. **All edits go through `store.commit`.**

```ts
const { store, workflowId, workflow, nodeTypes, lookup, expressionFields } =
  useEditor();
```

State (`store.getState()`), read in components with `useEditorState(selector)`; the selector must
return a stable value (a field of the state, not a new object):

```ts
interface EditorState {
  draft: Draft; // the live Draft; source of truth, the canvas derives from it
  selection: { nodeKeys: readonly string[]; edgeIds: readonly string[] };
  openedNodeKey: string | null; // "node opened": the panel shows this Node
  saveState: SaveState; // idle | pending | saving | saved | error
  issues: readonly ValidationIssue[]; // server validation problems (highlight Nodes/Edges)
  overlay: RunOverlay | null; // the Run being shown, or null while editing
  overlayClearedByEdit: boolean; // an edit just cleared an overlay: tell the user
  canUndo: boolean;
  canRedo: boolean;
  view: EditorViewState; // browser-kept view state, see below
}
```

Convenience hooks: `useDraft()`, `useOpenedNode()`, `useDisplayedGraph()` (below).

Actions:

```ts
store.commit(next: Draft, options?: {
  coalesceKey?: string;     // same key within 1 s = one undo step (typing in a field)
  keepOverlay?: boolean;    // do not clear the Run overlay (use for moves)
  selection?: Partial<Selection>;  // set the selection in the same step (select the Node you added)
  openNode?: string | null; // set the opened Node in the same step (keep the panel open on rename)
}): void
store.beginGroup(); store.endGroup();   // everything in between is ONE undo step (a drag)
store.undo(); store.redo();             // ticket 04 binds the keys; the top bar buttons exist
store.select({ nodeKeys, edgeIds });  store.selectNode(key | null);
store.openNode(key | null);            // ticket 04 calls it on double-click, ticket 05 reads it
store.setIssues(issues);               // publish and test run refusals
store.setOverlay(overlay | null);      // ticket 06
store.updateView({ triggerPositions }) // see below
store.flush(): Promise<void>           // save now; Test Run and Publish call it first
store.subscribe(listener); store.getState();
```

Rules:

- `commit` ignores a Draft whose JSON did not change (so a form that re-reports its defaults never
  saves), schedules the autosave (800 ms quiet period, no overlapping saves, flush on leaving the
  editor), records one history step (100 kept), drops the redo steps, and prunes selection and
  opened Node keys that no longer exist. A real change clears the overlay unless `keepOverlay`.
- Undo and redo restore a whole Draft and autosave it. Group drags with `beginGroup` on drag start
  and `endGroup` on drag stop.
- Pure Draft edits live in `graph.ts` (`withNode`, `withEdge`, `withoutNode`, `withNodeConfig`,
  `withNodePosition`, ...) and `rename.ts` (`renameNodeKey`). Build the next Draft with them and
  `commit` it. Never mutate `state.draft`.
- The overlay, selection, opened Node and view state are **never** written to the Draft.
- **View state** (`state.view`, `store.updateView`) is for things that are not graph: Trigger card
  positions (`triggerPositions` by Trigger id, ticket 05). It is kept in `localStorage` per
  Workflow, is not in the undo history, and is never autosaved to the server. Add optional keys to
  `EditorViewState` in `seams.ts`.

## 3. The node-type registry (`registry.ts`)

```ts
export const CANVAS_NODE_TYPES = {
  draftNode: DraftNodeTile,
  triggerCard: TriggerCard,
};
```

React Flow `nodeTypes`; the canvas passes it straight through and **renders whatever is in it**.

- `draftNode`: a Draft Node. Owner 04, `canvas/DraftNodeTile.tsx`. Data type `DraftNodeData`
  (`graph.ts`), flow node type `DraftFlowNode`.
- `triggerCard`: a Trigger shown as a card to the left of the Root Nodes. Owner 05,
  `triggers/TriggerCard.tsx`. Data type `TriggerCardData`, flow node type `TriggerFlowNode`. It is
  **not** a Draft Node: it never enters the Draft, and its position goes in `state.view`. It has one
  source handle with id `main`; the canvas must let an Edge start from it with no `from` Node
  (ticket 04 renders it and ticket 05 supplies the cards; an Edge from a card is a visual link to
  a Root Node, not a Draft Edge).

Each ticket edits only its own import line and entry in `registry.ts`.

## 4. Node tile status (`nodeStatus.ts`)

```ts
type NodeStatus =
  | "idle"
  | "running"
  | "succeeded"
  | "failed"
  | "skipped"
  | "waiting";
NODE_STATUS_META[status]; // { label, icon, text, badge, ring, spin } for a tile, never colour alone
nodeStatusFromStep("upstream_failed"); // server Step status -> NodeStatus (ticket 06)
```

`DraftNodeData.status` is the tile's status prop (default `idle`); `DraftNodeData.childRuns`
(`{ count, href }`) is set for a Loop or Sub-workflow Node. `toFlowNodes` fills both from the
overlay. **06 sets, 04 draws:**

```ts
interface RunOverlay {
  runId: string;
  nodes: Record<
    nodeKey,
    { status: NodeStatus; childRuns?: { count: number; href: string } }
  >;
  edges: Record<edgeId, "fired" | "skipped" | "upstream_failed">;
  graph?: Draft | null; // set: the canvas shows THIS graph read-only (a past Run on its own Version)
}
```

- 06 calls `store.setOverlay(overlay)` on every playback update, and `store.setOverlay(null)` to
  return to editing. It never edits the Draft.
- 04's canvas reads `useDisplayedGraph()` -> `{ graph, readOnly }` (the overlay's graph when set,
  else the Draft) and disables dragging, connecting and deleting when `readOnly`. It draws
  `overlay.edges` through the `aw-edge--fired | --skipped | --upstream_failed` classes that
  `toFlowEdges` adds (styles are in `canvas/canvas.css`).
- A real edit clears the overlay by itself and sets `overlayClearedByEdit` so 06 can say so.
- A placeholder tile already draws all six statuses with an icon and a label as well as colour.

## 5. Last Run data (`runview/lastRun.ts`)

```ts
useLastRunSteps(): Readonly<Record<nodeKey, LastRunStep>>   // stable empty object when no Run
useLastRunStep(nodeKey: string | null): LastRunStep | undefined

interface LastRunStep {
  nodeKey: string; runId: string; status: NodeStatus;
  input: unknown; output: unknown; error: unknown;
  attempts: readonly StepAttempt[];   // empty while loading
}
```

Ticket 06 replaces the bodies (keep names and types). Ticket 05 uses them for the panel's input
and output panes and Template autocomplete (the shape of `output`). Until 06 merges they return
nothing: show an empty state.

## 6. Node visuals (`nodeVisuals.ts`)

```ts
visualFor(type): { icon: LucideIcon; category: NodeCategory; label: string; description: string }
categoryStyleFor(type): { label; color; order }      // color is a CSS colour for the tile tint
CATEGORY_STYLES  // flow, data, network, communication, wait, other (picker order)
NODE_VISUALS     // add an entry when a Node type is added to the server
triggerVisualFor(kind): { icon; label; color }       // webhook | schedule | polling | manual
```

An unknown type gets the generic fallback (a box icon, category `other`, labelled with the type),
so a new server Node type needs no change here to look acceptable. 04 may add categories and icons;
05 and 07 use `triggerVisualFor` for Trigger icons.

## 7. Routes and navigation

The final route table is in `src/routes.tsx` and the sidebar in `app/Shell.tsx` (`NAV`). There is
no sign-in, account menu or Workspace picker; `/` redirects to `/workflows`.

| Path                      | Page file                                                                   | Owner                               |
| ------------------------- | --------------------------------------------------------------------------- | ----------------------------------- |
| `/workflows`              | `pages/WorkflowsPage.tsx`                                                   | 07 (home; currently a minimal list) |
| `/workflows/:id/edit`     | `pages/WorkflowEditorPage.tsx` -> `editor/Editor.tsx`                       | 03 to 06                            |
| `/workflows/:id/versions` | `pages/WorkflowVersionsPage.tsx`                                            | 07                                  |
| `/runs`, `/runs/:runId`   | `pages/RunsPage.tsx`, `pages/RunPage.tsx`                                   | 06                                  |
| `/approvals`              | `pages/ApprovalsPage.tsx`                                                   | 06                                  |
| `/failed-runs`            | `pages/DeadLetterPage.tsx` (titled "Failed runs"; `/dead-letter` redirects) | 06                                  |
| `/credentials`            | `pages/CredentialsPage.tsx` (stub)                                          | 05                                  |
| `/settings`               | `pages/SettingsPage.tsx` (stub)                                             | 05                                  |

Replace the body of your page file; keep its export name, so `routes.tsx` does not change. Wrap
ordinary pages in `<Page>` / `<PageHeader>` (`components/page.tsx`). The editor is full-bleed and
does not use `Page`; inside the editor the sidebar shrinks to an icon rail.

## 8. Query modules (`api/queries/`)

One module per area. Hooks and query keys live in the module, fetchers in `api/<area>.ts`. There
is **no barrel**: import from the module (`../api/queries/runs`). A ticket edits only its own
modules.

| Module           | Holds                                                                                                                                       | Owner    |
| ---------------- | ------------------------------------------------------------------------------------------------------------------------------------------- | -------- |
| `workflows.ts`   | Workflow list/detail, rename, Draft save, Publish, Versions, rollback, Body updates. Add overview, import, export, duplicate, starters here | 07       |
| `runs.ts`        | Test Run, Run snapshot and view, history, Attempts, Failed runs (dead letter), cancel, replay, re-run                                       | 06       |
| `approvals.ts`   | pending Approvals, decision                                                                                                                 | 06       |
| `nodeTypes.ts`   | the Node catalog (kept for the session)                                                                                                     | skeleton |
| `credentials.ts` | Credentials list. Add create, update, delete, kinds                                                                                         | 05       |
| `triggers.ts`    | key only; add Trigger hooks (fetchers in `api/triggers.ts`)                                                                                 | 05       |
| `settings.ts`    | keys only; add settings and system hooks (fetchers in `api/settings.ts`)                                                                    | 05       |

`api/client.ts` has no authentication and no 401 handling: the app runs on the user's own machine.
Do not call any `/auth/` endpoint. The generated `api/schema.d.ts` and `openapi.json` belong to
ticket 01.

## 9. Conventions

- The UI says "Run", never "Execution"; "Failed runs", never "Dead letter"; "Starter workflows"
  for the gallery (a "Template" is a `{{ }}` value).
- Behaviour tests with Testing Library against rendered components, using `test/fetchStub.ts`; no
  snapshots. Radix primitives work in jsdom (the setup file polyfills pointer capture and
  `matchMedia`). React Flow hides nodes from assistive tech until measured, so in jsdom query a
  tile by `[data-node-key]` and a badge with `getByLabelText`.
- Tile test hooks: `data-node-key`, `data-status`, `data-invalid="true"`, `data-known`.
- Autosave never changes: `DraftSaver` through the store. Do not add another save path.
- Theme: `useTheme()` from `src/theme.ts` (`choice`, `resolved`, `setChoice`); the Settings page
  (05) uses it for the theme choice.
