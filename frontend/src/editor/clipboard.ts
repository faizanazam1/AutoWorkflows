/**
 * Copy, cut, paste and duplicate for a selection of Nodes. The clipboard holds the selected
 * Nodes and the Edges between them as JSON text, so it also pastes into another Workflow's editor.
 *
 * Pasted Nodes keep their key when it is free and get a fresh one (`name_2`) when it is taken.
 * Templates and JSONata that name a renamed copied Node are rewritten to the new key. A Template
 * that names a Node that was not copied is kept, and validation flags it.
 */
import type { Draft, DraftEdge, DraftNode } from "../api/types";
import { nextNodeKey, nodePosition } from "./graph";
import { type ExpressionFieldLookup, renameNodeKey } from "./rename";

export const CLIPBOARD_KIND = "autoworkflows/nodes";

export interface ClipboardPayload {
  kind: typeof CLIPBOARD_KIND;
  version: 1;
  nodes: DraftNode[];
  edges: DraftEdge[];
}

/** The Nodes with these keys and the Edges that start and end inside them. Null when none. */
export function copySelection(
  draft: Draft,
  keys: readonly string[],
): ClipboardPayload | null {
  const chosen = new Set(keys);
  const nodes = draft.nodes.filter((node) => chosen.has(node.key));
  if (nodes.length === 0) return null;
  const edges = draft.edges.filter(
    (edge) => chosen.has(edge.from) && chosen.has(edge.to),
  );
  return {
    kind: CLIPBOARD_KIND,
    version: 1,
    nodes: structuredClone(nodes),
    edges: structuredClone(edges),
  };
}

export function serializeClipboard(payload: ClipboardPayload): string {
  return JSON.stringify(payload);
}

/** Reads clipboard text. Null when it is not something this editor copied. */
export function parseClipboard(text: string): ClipboardPayload | null {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    return null;
  }
  if (typeof value !== "object" || value === null) return null;
  const payload = value as Partial<ClipboardPayload>;
  if (payload.kind !== CLIPBOARD_KIND || payload.version !== 1) return null;
  if (!Array.isArray(payload.nodes) || !Array.isArray(payload.edges)) {
    return null;
  }
  const nodesOk = payload.nodes.every(
    (node) =>
      typeof node === "object" &&
      node !== null &&
      typeof node.key === "string" &&
      typeof node.type === "string" &&
      typeof node.type_version === "number",
  );
  if (!nodesOk) return null;
  return {
    kind: CLIPBOARD_KIND,
    version: 1,
    nodes: payload.nodes.map((node) => ({
      ...node,
      config: node.config ?? {},
    })),
    edges: payload.edges.filter(
      (edge) =>
        typeof edge === "object" &&
        edge !== null &&
        typeof edge.from === "string" &&
        typeof edge.to === "string" &&
        typeof edge.port === "string",
    ),
  };
}

function baseOf(key: string): string {
  const stripped = key.replace(/_\d+$/, "");
  return (stripped === "" ? key : stripped).slice(0, 30);
}

export interface PasteResult {
  draft: Draft;
  /** The keys of the pasted Nodes, in clipboard order. */
  keys: string[];
}

/**
 * Adds the clipboard's Nodes and Edges to the Draft. `offset` moves them on the canvas, so a
 * paste into the same Workflow does not sit on top of the original. `edgeId` makes Edge ids.
 */
export function pasteIntoDraft(
  draft: Draft,
  payload: ClipboardPayload,
  expressionFields: ExpressionFieldLookup,
  offset: { x: number; y: number },
  edgeId: () => string,
): PasteResult {
  const taken = new Set(draft.nodes.map((node) => node.key));
  const finalKeys = new Map<string, string>();
  for (const node of payload.nodes) {
    const key = taken.has(node.key)
      ? nextNodeKey(baseOf(node.key), taken)
      : node.key;
    taken.add(key);
    finalKeys.set(node.key, key);
  }

  // Rename through temporary keys so a copy named `a_2` cannot collide with another copied Node.
  const clipKeys = new Set(payload.nodes.map((node) => node.key));
  let prefix = "zz_paste_";
  while ([...clipKeys].some((key) => key.startsWith(prefix))) prefix += "z";
  let scratch: Draft = {
    schema_version: 1,
    nodes: payload.nodes,
    edges: payload.edges,
  };
  const renamed = payload.nodes.filter(
    (node) => finalKeys.get(node.key) !== node.key,
  );
  renamed.forEach((node, index) => {
    scratch = renameNodeKey(
      scratch,
      node.key,
      `${prefix}${index}`,
      expressionFields,
    );
  });
  renamed.forEach((node, index) => {
    scratch = renameNodeKey(
      scratch,
      `${prefix}${index}`,
      finalKeys.get(node.key) as string,
      expressionFields,
    );
  });

  const nodes = scratch.nodes.map((node, index) => {
    const at = nodePosition(payload.nodes[index] as DraftNode, index);
    return {
      ...node,
      ui: { ...node.ui, x: at.x + offset.x, y: at.y + offset.y },
    };
  });
  const edges = scratch.edges.map((edge) => ({ ...edge, id: edgeId() }));
  return {
    draft: {
      ...draft,
      nodes: [...draft.nodes, ...nodes],
      edges: [...draft.edges, ...edges],
    },
    keys: nodes.map((node) => node.key),
  };
}

/** Removes the selected Nodes and Edges (and the Edges of the removed Nodes) in one edit. */
export function deleteSelection(
  draft: Draft,
  nodeKeys: readonly string[],
  edgeIds: readonly string[],
): Draft {
  const keys = new Set(nodeKeys);
  const ids = new Set(edgeIds);
  return {
    ...draft,
    nodes: draft.nodes.filter((node) => !keys.has(node.key)),
    edges: draft.edges.filter(
      (edge) => !ids.has(edge.id) && !keys.has(edge.from) && !keys.has(edge.to),
    ),
  };
}
