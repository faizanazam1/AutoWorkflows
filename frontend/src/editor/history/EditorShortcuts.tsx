/**
 * Keyboard bindings and the clipboard for the editor. Mounted once by the skeleton, renders
 * nothing. Undo and redo, delete, select all, duplicate, "add a step", tidy up and the cheat sheet
 * are keys; copy, cut and paste use the browser's clipboard events, so they also work between
 * Workflows and between tabs. The bindings stay out of the way of text fields and dialogs.
 */
import { useEffect } from "react";
import { canvasUiFor } from "../canvas/canvasUi";
import { useTidyUp } from "../canvas/tidy";
import {
  copySelection,
  deleteSelection,
  parseClipboard,
  pasteIntoDraft,
  serializeClipboard,
} from "../clipboard";
import { NODE_ERROR_PORT } from "../graph";
import type { DraftStore } from "../store/draftStore";
import { useEditor } from "../store/EditorProvider";

const PASTE_STEP = 40;

function isEditable(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.isContentEditable ||
    ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)
  );
}

function inDialog(target: EventTarget | null): boolean {
  return (
    target instanceof Element && target.closest('[role="dialog"]') !== null
  );
}

function isReadOnly(store: DraftStore): boolean {
  return store.getState().overlay?.graph != null;
}

export function EditorShortcuts() {
  const { store, expressionFields, lookup } = useEditor();
  const tidyUp = useTidyUp();

  useEffect(() => {
    const ui = canvasUiFor(store);
    // The text last pasted and how many times, so each paste of it lands a little further on.
    let lastPaste: { text: string; count: number } = { text: "", count: 0 };

    function copyText(): string | null {
      const state = store.getState();
      const payload = copySelection(state.draft, state.selection.nodeKeys);
      return payload === null ? null : serializeClipboard(payload);
    }

    function paste(text: string, step: number): boolean {
      const payload = parseClipboard(text);
      if (payload === null || payload.nodes.length === 0) return false;
      const count = lastPaste.text === text ? lastPaste.count + step : step;
      lastPaste = { text, count };
      const offset = { x: PASTE_STEP * count, y: PASTE_STEP * count };
      const result = pasteIntoDraft(
        store.getState().draft,
        payload,
        expressionFields,
        offset,
        () => crypto.randomUUID(),
      );
      store.commit(result.draft, {
        selection: { nodeKeys: result.keys, edgeIds: [] },
      });
      return true;
    }

    function removeSelection() {
      const { draft, selection } = store.getState();
      if (selection.nodeKeys.length === 0 && selection.edgeIds.length === 0) {
        return;
      }
      store.commit(
        deleteSelection(draft, selection.nodeKeys, selection.edgeIds),
      );
    }

    function onCopy(event: ClipboardEvent, cut: boolean) {
      if (isEditable(event.target) || inDialog(event.target)) return;
      if (isReadOnly(store) && cut) return;
      const text = copyText();
      if (text === null) return;
      event.clipboardData?.setData("text/plain", text);
      event.preventDefault();
      lastPaste = { text, count: 0 };
      if (cut) removeSelection();
    }

    function onPaste(event: ClipboardEvent) {
      if (isEditable(event.target) || inDialog(event.target)) return;
      if (isReadOnly(store)) return;
      const text = event.clipboardData?.getData("text/plain") ?? "";
      if (paste(text, 1)) event.preventDefault();
    }

    function onKeyDown(event: KeyboardEvent) {
      if (event.defaultPrevented) return;
      if (isEditable(event.target) || inDialog(event.target)) return;
      const mod = event.ctrlKey || event.metaKey;
      const key = event.key.toLowerCase();
      const readOnly = isReadOnly(store);

      if (key === "?" && !mod) {
        event.preventDefault();
        ui.setCheatSheet(true);
        return;
      }
      if (readOnly) return;

      if (mod && key === "z") {
        event.preventDefault();
        if (event.shiftKey) store.redo();
        else store.undo();
      } else if (mod && key === "y") {
        event.preventDefault();
        store.redo();
      } else if (mod && key === "a") {
        event.preventDefault();
        store.select({
          nodeKeys: store.getState().draft.nodes.map((node) => node.key),
        });
      } else if (mod && key === "d") {
        event.preventDefault();
        const text = copyText();
        if (text !== null) paste(text, 1);
      } else if (!mod && (key === "delete" || key === "backspace")) {
        const { selection } = store.getState();
        if (selection.nodeKeys.length + selection.edgeIds.length > 0) {
          event.preventDefault();
          removeSelection();
        }
      } else if (!mod && key === "escape") {
        store.select({});
      } else if (
        !mod &&
        event.shiftKey &&
        event.altKey &&
        event.code === "KeyT"
      ) {
        event.preventDefault();
        tidyUp();
      } else if (!mod && !event.altKey && !event.shiftKey && key === "n") {
        event.preventDefault();
        const { draft, selection } = store.getState();
        const [only] = selection.nodeKeys;
        const node =
          selection.nodeKeys.length === 1
            ? draft.nodes.find((candidate) => candidate.key === only)
            : undefined;
        if (node) {
          const ports = lookup(node.type, node.type_version)?.ports ?? [];
          const open = [...ports, NODE_ERROR_PORT].find(
            (port) =>
              !draft.edges.some((e) => e.from === node.key && e.port === port),
          );
          ui.openPicker({
            source: open
              ? { kind: "port", nodeKey: node.key, port: open }
              : { kind: "free" },
          });
        } else {
          ui.openPicker({ source: { kind: "free" } });
        }
      }
    }

    const copyListener = (event: ClipboardEvent) => onCopy(event, false);
    const cutListener = (event: ClipboardEvent) => onCopy(event, true);
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("copy", copyListener);
    document.addEventListener("cut", cutListener);
    document.addEventListener("paste", onPaste);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("copy", copyListener);
      document.removeEventListener("cut", cutListener);
      document.removeEventListener("paste", onPaste);
    };
  }, [store, expressionFields, lookup, tidyUp]);

  return null;
}
