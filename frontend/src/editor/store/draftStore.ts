/**
 * The editor's one shared store: the Draft, the selection, the save state, the validation
 * problems, the Run overlay and the undo history. Every edit goes through `commit`, so autosave,
 * history and the overlay stay in step. The store knows nothing about React or HTTP: the editor
 * provider (EditorProvider.tsx) passes `save` and reads state through hooks.
 *
 * Autosave and flush-on-leave are the DraftSaver's (draftSaver.ts): a change is saved after a
 * quiet period, saves never overlap, `flush` saves at once and is what Publish and Test Run call
 * first, because the server publishes and runs the stored Draft, not the one on screen.
 */
import { toApiError, type ValidationIssue } from "../../api/client";
import type { Draft } from "../../api/types";
import { DraftSaver, type SaveState } from "../draftSaver";
import type { EditorViewState, RunOverlay } from "../seams";

export interface Selection {
  nodeKeys: readonly string[];
  edgeIds: readonly string[];
}

export interface EditorState {
  /** The Draft being edited. The source of truth: the canvas is derived from it. */
  draft: Draft;
  selection: Selection;
  /** The Node whose panel is open ("node opened"), or null. Set by double-click. */
  openedNodeKey: string | null;
  saveState: SaveState;
  /** The problems the server stored with the Draft, replaced by each save's answer. */
  issues: readonly ValidationIssue[];
  /** The Run being shown on the canvas, or null while editing. */
  overlay: RunOverlay | null;
  /** True after an edit cleared an overlay, until the next `setOverlay`. Show it to the user. */
  overlayClearedByEdit: boolean;
  canUndo: boolean;
  canRedo: boolean;
  /** Browser-kept view state (Trigger card positions). Not in the Draft, not in the history. */
  view: EditorViewState;
}

export interface CommitOptions {
  /**
   * Commits with the same key within COALESCE_MS of each other become one undo step. Use it for
   * typing in a config field: `coalesceKey: "config:<nodeKey>"`.
   */
  coalesceKey?: string;
  /** Keep the Run overlay although the Draft changed. Use it for moves, which change no graph. */
  keepOverlay?: boolean;
  /** Replace the selection in the same step (for example, select the Node just added). */
  selection?: Partial<Selection>;
  /** Replace the opened Node in the same step (for example, keep the panel open on a rename). */
  openNode?: string | null;
}

export interface DraftStoreOptions {
  draft: Draft;
  issues?: readonly ValidationIssue[];
  /** Stores the Draft and returns the problems the server found in it. */
  save: (draft: Draft) => Promise<ValidationIssue[]>;
  autosaveDelayMs?: number;
  historyLimit?: number;
  /** Where the view state is kept. Omit to keep it in memory only. */
  viewStorageKey?: string;
}

export const HISTORY_LIMIT = 100;
export const COALESCE_MS = 1000;

const EMPTY_SELECTION: Selection = { nodeKeys: [], edgeIds: [] };

function sameKeys(a: readonly string[], b: readonly string[]): boolean {
  return a.length === b.length && a.every((value, index) => value === b[index]);
}

function loadView(storageKey: string | undefined): EditorViewState {
  const empty: EditorViewState = { triggerPositions: {} };
  if (storageKey === undefined) return empty;
  try {
    const raw = localStorage.getItem(storageKey);
    if (raw === null) return empty;
    const parsed = JSON.parse(raw) as Partial<EditorViewState>;
    return { ...empty, ...parsed };
  } catch {
    return empty;
  }
}

export class DraftStore {
  private state: EditorState;
  private readonly listeners = new Set<() => void>();
  private readonly saver: DraftSaver<Draft>;
  private readonly historyLimit: number;
  private readonly viewStorageKey: string | undefined;

  private past: Draft[] = [];
  private future: Draft[] = [];
  private currentJson: string;
  private groupDepth = 0;
  private groupBase: Draft | null = null;
  private lastCoalesce: { key: string; at: number } | null = null;

  constructor(options: DraftStoreOptions) {
    this.historyLimit = options.historyLimit ?? HISTORY_LIMIT;
    this.viewStorageKey = options.viewStorageKey;
    this.currentJson = JSON.stringify(options.draft);
    this.state = {
      draft: options.draft,
      selection: EMPTY_SELECTION,
      openedNodeKey: null,
      saveState: { status: "idle" },
      issues: options.issues ?? [],
      overlay: null,
      overlayClearedByEdit: false,
      canUndo: false,
      canRedo: false,
      view: loadView(options.viewStorageKey),
    };
    this.saver = new DraftSaver<Draft>({
      delayMs: options.autosaveDelayMs,
      onState: (saveState) => this.patch({ saveState }),
      save: async (draft) => {
        try {
          this.patch({ issues: await options.save(draft) });
        } catch (error) {
          // Only a refusal that names problems replaces them. A network failure keeps them.
          const failure = toApiError(error);
          if (failure.errors.length > 0) this.patch({ issues: failure.errors });
          throw error;
        }
      },
    });
  }

  // ---- reading -------------------------------------------------------------------------------

  getState = (): EditorState => this.state;

  /** Calls `listener` after every change. Returns the function that stops it. */
  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  // ---- editing -------------------------------------------------------------------------------

  /**
   * Replaces the Draft. Does nothing when the graph JSON did not change, so selecting a Node or a
   * form that re-reports its defaults never saves. A real change is recorded in the history,
   * schedules an autosave and clears the Run overlay (unless `keepOverlay`).
   */
  commit(next: Draft, options: CommitOptions = {}): void {
    const json = JSON.stringify(next);
    const changed = json !== this.currentJson;
    const selectionPatch = this.selectionPatch(next, options);

    if (!changed) {
      if (Object.keys(selectionPatch).length > 0) this.patch(selectionPatch);
      return;
    }

    if (this.groupDepth === 0) this.recordHistory(options.coalesceKey);
    this.future = [];
    this.currentJson = json;
    this.saver.schedule(next);
    this.patch({
      draft: next,
      ...selectionPatch,
      ...this.overlayPatch(options.keepOverlay === true),
    });
  }

  /** Starts a group: every commit until the matching `endGroup` is one undo step. Nestable. */
  beginGroup(): void {
    if (this.groupDepth === 0) this.groupBase = this.state.draft;
    this.groupDepth += 1;
  }

  /** Ends a group. The step is recorded only if the Draft really changed since `beginGroup`. */
  endGroup(): void {
    if (this.groupDepth === 0) return;
    this.groupDepth -= 1;
    if (this.groupDepth > 0) return;
    const base = this.groupBase;
    this.groupBase = null;
    this.lastCoalesce = null;
    if (base !== null && JSON.stringify(base) !== this.currentJson) {
      this.pushPast(base);
      this.patch({});
    }
  }

  undo(): void {
    const previous = this.past.pop();
    if (previous === undefined) return;
    this.future.push(this.state.draft);
    this.restore(previous);
  }

  redo(): void {
    const next = this.future.pop();
    if (next === undefined) return;
    this.pushPast(this.state.draft);
    this.restore(next);
  }

  // ---- selection and panel -------------------------------------------------------------------

  /** Replaces the selection. Omitted parts are cleared. Does nothing when nothing changed. */
  select(selection: Partial<Selection>): void {
    const next: Selection = {
      nodeKeys: selection.nodeKeys ?? [],
      edgeIds: selection.edgeIds ?? [],
    };
    if (
      sameKeys(next.nodeKeys, this.state.selection.nodeKeys) &&
      sameKeys(next.edgeIds, this.state.selection.edgeIds)
    ) {
      return;
    }
    this.patch({ selection: next });
  }

  /** Selects exactly one Node, or nothing for null. */
  selectNode(key: string | null): void {
    this.select({ nodeKeys: key === null ? [] : [key] });
  }

  /** "Node opened": the panel (ticket 05) shows this Node. Null closes it. */
  openNode(key: string | null): void {
    if (key === this.state.openedNodeKey) return;
    this.patch({ openedNodeKey: key });
  }

  // ---- problems, overlay, view ---------------------------------------------------------------

  setIssues(issues: readonly ValidationIssue[]): void {
    this.patch({ issues });
  }

  /** Shows a Run on the canvas, or stops showing one for null. */
  setOverlay(overlay: RunOverlay | null): void {
    this.patch({ overlay, overlayClearedByEdit: false });
  }

  /** Merges into the browser-kept view state. Not part of the history and never autosaved. */
  updateView(update: Partial<EditorViewState>): void {
    const view = { ...this.state.view, ...update };
    if (this.viewStorageKey !== undefined) {
      try {
        localStorage.setItem(this.viewStorageKey, JSON.stringify(view));
      } catch {
        // Not remembered across visits, still kept for this one.
      }
    }
    this.patch({ view });
  }

  // ---- saving --------------------------------------------------------------------------------

  /** Saves what is pending now and waits. Rejects with the save error if the save fails. */
  flush(): Promise<void> {
    return this.saver.flush();
  }

  // ---- internals -----------------------------------------------------------------------------

  private recordHistory(coalesceKey: string | undefined): void {
    const now = Date.now();
    const last = this.lastCoalesce;
    if (
      coalesceKey !== undefined &&
      last !== null &&
      last.key === coalesceKey &&
      now - last.at < COALESCE_MS
    ) {
      this.lastCoalesce = { key: coalesceKey, at: now };
      return;
    }
    this.pushPast(this.state.draft);
    this.lastCoalesce =
      coalesceKey === undefined ? null : { key: coalesceKey, at: now };
  }

  private pushPast(draft: Draft): void {
    this.past.push(draft);
    if (this.past.length > this.historyLimit) this.past.shift();
  }

  private restore(draft: Draft): void {
    this.lastCoalesce = null;
    this.currentJson = JSON.stringify(draft);
    this.saver.schedule(draft);
    this.patch({
      draft,
      ...this.selectionPatch(draft, {}),
      ...this.overlayPatch(false),
    });
  }

  private overlayPatch(keep: boolean): Partial<EditorState> {
    if (keep || this.state.overlay === null) return {};
    return { overlay: null, overlayClearedByEdit: true };
  }

  /** The selection and opened Node after `draft` replaces the Draft: keys that vanished go. */
  private selectionPatch(
    draft: Draft,
    options: CommitOptions,
  ): Partial<EditorState> {
    const keys = new Set(draft.nodes.map((node) => node.key));
    const edgeIds = new Set(draft.edges.map((edge) => edge.id));
    const chosen = options.selection;
    const nodeKeys = (chosen?.nodeKeys ?? this.state.selection.nodeKeys).filter(
      (key) => keys.has(key),
    );
    const selectedEdges = (
      chosen?.edgeIds ?? (chosen ? [] : this.state.selection.edgeIds)
    ).filter((id) => edgeIds.has(id));
    const patch: Partial<EditorState> = {};
    if (
      !sameKeys(nodeKeys, this.state.selection.nodeKeys) ||
      !sameKeys(selectedEdges, this.state.selection.edgeIds)
    ) {
      patch.selection = { nodeKeys, edgeIds: selectedEdges };
    }
    const opened =
      options.openNode !== undefined
        ? options.openNode
        : this.state.openedNodeKey;
    const openedValid = opened !== null && keys.has(opened) ? opened : null;
    if (openedValid !== this.state.openedNodeKey) {
      patch.openedNodeKey = openedValid;
    }
    return patch;
  }

  private patch(partial: Partial<EditorState>): void {
    this.state = {
      ...this.state,
      ...partial,
      canUndo: this.past.length > 0,
      canRedo: this.future.length > 0,
    };
    for (const listener of [...this.listeners]) listener();
  }
}
