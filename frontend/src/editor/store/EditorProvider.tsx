/**
 * Puts the editor's shared state in React: one DraftStore per open Workflow, the Node type
 * catalog, and the Workflow's identity. Slots read it through the hooks below; nothing else
 * should hold editor state.
 */
import {
  createContext,
  type ReactNode,
  useContext,
  useEffect,
  useMemo,
  useState,
  useSyncExternalStore,
} from "react";
import { useSaveDraftMutation } from "../../api/queries/workflows";
import type { Draft, NodeTypeInfo, Workflow } from "../../api/types";
import type { NodeTypeLookup } from "../graph";
import type { ExpressionFieldLookup } from "../rename";
import { DraftStore, type EditorState } from "./draftStore";

export interface EditorContextValue {
  workflowId: string;
  /** The Workflow as the query cache has it now (name, enabled, active version). The Draft in it is only the first copy: the store holds the live one. */
  workflow: Workflow;
  store: DraftStore;
  /** The server's Node type catalog. */
  nodeTypes: readonly NodeTypeInfo[];
  lookup: NodeTypeLookup;
  expressionFields: ExpressionFieldLookup;
}

const EditorContext = createContext<EditorContextValue | null>(null);

export function typeChoice(info: NodeTypeInfo): string {
  return `${info.type}@${info.type_version}`;
}

export function EditorProvider({
  workflow,
  nodeTypes,
  children,
}: {
  workflow: Workflow;
  nodeTypes: readonly NodeTypeInfo[];
  children: ReactNode;
}) {
  const saveDraft = useSaveDraftMutation(workflow.id);

  // One store per editor. It reads the Draft once: later refreshes of the query never replace it.
  const [store] = useState(
    () =>
      new DraftStore({
        draft: workflow.draft,
        issues: workflow.draft_issues ?? [],
        viewStorageKey: `aw-editor-view:${workflow.id}`,
        save: async (draft: Draft) => {
          const saved = await saveDraft.mutateAsync(draft);
          return saved.draft_issues ?? [];
        },
      }),
  );

  // Leaving the editor saves what is still pending, so a quick edit before navigating is kept.
  useEffect(
    () => () => {
      void store.flush().catch(() => undefined);
    },
    [store],
  );

  const value = useMemo<EditorContextValue>(() => {
    const byKey = new Map(nodeTypes.map((info) => [typeChoice(info), info]));
    const lookup: NodeTypeLookup = (type, typeVersion) =>
      byKey.get(`${type}@${typeVersion}`);
    return {
      workflowId: workflow.id,
      workflow,
      store,
      nodeTypes,
      lookup,
      expressionFields: (type, typeVersion) =>
        lookup(type, typeVersion)?.expression_fields ?? [],
    };
  }, [workflow, store, nodeTypes]);

  return (
    <EditorContext.Provider value={value}>{children}</EditorContext.Provider>
  );
}

/** The editor's context. Throws outside an EditorProvider. */
export function useEditor(): EditorContextValue {
  const value = useContext(EditorContext);
  if (value === null) {
    throw new Error("useEditor must be used inside an EditorProvider");
  }
  return value;
}

/**
 * Reads part of the store's state and re-renders when that part changes. The selector must return
 * a value that is stable between calls (a field of the state, not a new object or array).
 */
export function useEditorState<T>(selector: (state: EditorState) => T): T {
  const { store } = useEditor();
  return useSyncExternalStore(store.subscribe, () =>
    selector(store.getState()),
  );
}

/** The Draft being edited. */
export function useDraft(): Draft {
  return useEditorState((state) => state.draft);
}

/**
 * The graph the canvas should show: the Run overlay's graph when a past Run is played back on its
 * own Version, otherwise the Draft. `readOnly` is true in the first case.
 */
export function useDisplayedGraph(): { graph: Draft; readOnly: boolean } {
  const draft = useEditorState((state) => state.draft);
  const overlayGraph = useEditorState((state) => state.overlay?.graph ?? null);
  return useMemo(
    () =>
      overlayGraph === null
        ? { graph: draft, readOnly: false }
        : { graph: overlayGraph, readOnly: true },
    [draft, overlayGraph],
  );
}

/** The Node whose panel is open, or null. */
export function useOpenedNode() {
  const draft = useDraft();
  const key = useEditorState((state) => state.openedNodeKey);
  return useMemo(
    () =>
      key === null ? null : (draft.nodes.find((n) => n.key === key) ?? null),
    [draft, key],
  );
}
