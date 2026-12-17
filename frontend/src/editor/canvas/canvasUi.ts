/**
 * The canvas's own UI state: the node picker request, the shortcut cheat sheet, the view toggles
 * and the "fit the view" command. It is shared by the canvas (which draws the picker) and the
 * keyboard bindings in history/ (which open it), and it is not part of the Draft or the history.
 * One per DraftStore, so two editors never share it.
 */
import { useMemo, useSyncExternalStore } from "react";
import type { AddRequest } from "../addNode";
import type { DraftStore } from "../store/draftStore";
import { useEditor } from "../store/EditorProvider";

export interface CanvasUiState {
  /** The open picker's request, or null while it is closed. */
  picker: AddRequest | null;
  cheatSheetOpen: boolean;
  minimap: boolean;
  snapToGrid: boolean;
  /** Bumped to ask the canvas to fit the whole graph in view (after Tidy up). */
  fitViewTick: number;
}

const PREFS_KEY = "aw-editor-canvas-prefs";

function loadPrefs(): Pick<CanvasUiState, "minimap" | "snapToGrid"> {
  const defaults = { minimap: false, snapToGrid: true };
  try {
    const raw = localStorage.getItem(PREFS_KEY);
    if (raw === null) return defaults;
    const parsed = JSON.parse(raw) as Partial<typeof defaults>;
    return {
      minimap: parsed.minimap ?? defaults.minimap,
      snapToGrid: parsed.snapToGrid ?? defaults.snapToGrid,
    };
  } catch {
    return defaults;
  }
}

export class CanvasUi {
  private state: CanvasUiState = {
    picker: null,
    cheatSheetOpen: false,
    fitViewTick: 0,
    ...loadPrefs(),
  };
  private readonly listeners = new Set<() => void>();

  getState = (): CanvasUiState => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  };

  openPicker(request: AddRequest): void {
    this.patch({ picker: request });
  }

  closePicker(): void {
    if (this.state.picker !== null) this.patch({ picker: null });
  }

  setCheatSheet(open: boolean): void {
    this.patch({ cheatSheetOpen: open });
  }

  setMinimap(minimap: boolean): void {
    this.patch({ minimap });
    this.savePrefs();
  }

  setSnapToGrid(snapToGrid: boolean): void {
    this.patch({ snapToGrid });
    this.savePrefs();
  }

  requestFitView(): void {
    this.patch({ fitViewTick: this.state.fitViewTick + 1 });
  }

  private savePrefs(): void {
    try {
      localStorage.setItem(
        PREFS_KEY,
        JSON.stringify({
          minimap: this.state.minimap,
          snapToGrid: this.state.snapToGrid,
        }),
      );
    } catch {
      // Kept for this visit only.
    }
  }

  private patch(partial: Partial<CanvasUiState>): void {
    this.state = { ...this.state, ...partial };
    for (const listener of [...this.listeners]) listener();
  }
}

const registry = new WeakMap<DraftStore, CanvasUi>();

export function canvasUiFor(store: DraftStore): CanvasUi {
  let ui = registry.get(store);
  if (!ui) {
    ui = new CanvasUi();
    registry.set(store, ui);
  }
  return ui;
}

/** The canvas UI of the open editor. */
export function useCanvasUi(): CanvasUi {
  const { store } = useEditor();
  return useMemo(() => canvasUiFor(store), [store]);
}

/** Reads part of the canvas UI state. The selector must return a stable value. */
export function useCanvasUiState<T>(selector: (state: CanvasUiState) => T): T {
  const ui = useCanvasUi();
  return useSyncExternalStore(ui.subscribe, () => selector(ui.getState()));
}
