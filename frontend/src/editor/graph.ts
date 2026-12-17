/**
 * Maps a Draft to React Flow nodes and edges, and builds the pieces a new Node needs.
 *
 * The Draft is the source of truth. The canvas is derived from it on every render, so the
 * canvas and the saved Draft cannot drift apart. A Node's position is stored in its `ui`
 * field ({x, y}); the backend keeps that field as it is.
 */
import type { Edge, Node } from "@xyflow/react";
import type { ValidationIssue } from "../api/client";
import type { Draft, DraftEdge, DraftNode, NodeTypeInfo } from "../api/types";
import type { NodeStatus } from "./nodeStatus";
import type { NodeOverlayEntry, RunOverlay } from "./seams";

/** The implicit port every Node has (domain/graph.py ERROR_PORT). */
export const NODE_ERROR_PORT = "error";
/** The one input handle every Node has. Edges always arrive here. */
export const NODE_INPUT_HANDLE = "in";
/** Set on an Edge that an issue names. Styled in canvas/canvas.css. */
export const EDGE_ERROR_CLASS = "aw-edge--error";

const KEY_BASE_MAX = 30;

export interface DraftNodeData extends Record<string, unknown> {
  key: string;
  /** The Node's own name, shown under its tile. The key is shown when there is none. */
  name?: string;
  type: string;
  typeVersion: number;
  /** The declared output ports, then the error port. */
  ports: string[];
  /** False when the type is not in the catalog, so the Node cannot be checked or configured. */
  known: boolean;
  /** The ports that already have an Edge leaving them. A "+" is shown on the others. */
  connectedPorts: string[];
  /** True when a validation issue names this Node. */
  invalid: boolean;
  /** What the Run overlay says about this Node. `idle` when no Run is shown. Ticket 06 sets it. */
  status: NodeStatus;
  /** Child Runs of a Loop or Sub-workflow Node, when the overlay has them. */
  childRuns?: NodeOverlayEntry["childRuns"];
}

export type DraftFlowNode = Node<DraftNodeData, "draftNode">;

export type NodeTypeLookup = (
  type: string,
  typeVersion: number,
) => NodeTypeInfo | undefined;

export interface IssueHighlights {
  nodeKeys: Set<string>;
  edgeIds: Set<string>;
}

/** Which Nodes and Edges the issues name. Issues with no node or edge (a count, say) highlight nothing. */
export function highlightsFor(
  issues: readonly ValidationIssue[],
): IssueHighlights {
  const nodeKeys = new Set<string>();
  const edgeIds = new Set<string>();
  for (const issue of issues) {
    if (issue.node_key !== undefined) nodeKeys.add(issue.node_key);
    if (issue.edge_id !== undefined) edgeIds.add(issue.edge_id);
  }
  return { nodeKeys, edgeIds };
}

/** Where a Node with no saved position goes: a grid of four columns, left to right, then down. */
export function defaultPosition(index: number): { x: number; y: number } {
  return { x: 80 + (index % 4) * 240, y: 80 + Math.floor(index / 4) * 160 };
}

export function nodePosition(
  node: DraftNode,
  index: number,
): { x: number; y: number } {
  const ui = node.ui;
  if (ui && typeof ui.x === "number" && typeof ui.y === "number") {
    return { x: ui.x, y: ui.y };
  }
  return defaultPosition(index);
}

/** The first `<type>_<n>` key that no Node uses. Keys follow the server's pattern. */
export function nextNodeKey(type: string, existing: Iterable<string>): string {
  const taken = new Set(existing);
  const base = type
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .slice(0, KEY_BASE_MAX)
    .replace(/_+$/, "");
  for (let n = 1; ; n += 1) {
    const key = `${base || "node"}_${n}`;
    if (!taken.has(key)) return key;
  }
}

export function toFlowNodes(
  draft: Draft,
  lookup: NodeTypeLookup,
  highlights: IssueHighlights,
  selected: string | readonly string[] | null,
  overlay: RunOverlay | null = null,
): DraftFlowNode[] {
  const selectedKeys = new Set(
    selected === null
      ? []
      : typeof selected === "string"
        ? [selected]
        : selected,
  );
  return draft.nodes.map((node, index) => {
    const info = lookup(node.type, node.type_version);
    const ports = [...(info?.ports ?? []), NODE_ERROR_PORT];
    const entry = overlay?.nodes[node.key];
    const connectedPorts = [
      ...new Set(
        draft.edges
          .filter((edge) => edge.from === node.key)
          .map((edge) => edge.port),
      ),
    ];
    return {
      id: node.key,
      type: "draftNode",
      position: nodePosition(node, index),
      selected: selectedKeys.has(node.key),
      data: {
        key: node.key,
        name: node.name,
        type: node.type,
        typeVersion: node.type_version,
        ports,
        connectedPorts,
        known: info !== undefined,
        invalid: highlights.nodeKeys.has(node.key),
        status: entry?.status ?? "idle",
        childRuns: entry?.childRuns,
      },
    };
  });
}

/** The class an Edge gets for what a Run did on it, so playback can style fired and dimmed Edges. */
export function edgeRunClass(state: string | undefined): string | undefined {
  return state === undefined ? undefined : `aw-edge--${state}`;
}

export function toFlowEdges(
  draft: Draft,
  highlights: IssueHighlights,
  overlay: RunOverlay | null = null,
): Edge[] {
  return draft.edges.map((edge: DraftEdge) => ({
    id: edge.id,
    type: "draftEdge",
    source: edge.from,
    sourceHandle: edge.port,
    target: edge.to,
    targetHandle: NODE_INPUT_HANDLE,
    label: edge.port,
    className:
      [
        highlights.edgeIds.has(edge.id) ? EDGE_ERROR_CLASS : undefined,
        edgeRunClass(overlay?.edges[edge.id]),
      ]
        .filter(Boolean)
        .join(" ") || undefined,
  }));
}

/** Stores a Node's canvas position in its ui field. Other fields of `ui` are kept. */
export function withNodePosition(
  draft: Draft,
  key: string,
  position: { x: number; y: number },
): Draft {
  return {
    ...draft,
    nodes: draft.nodes.map((node) =>
      node.key === key
        ? { ...node, ui: { ...node.ui, x: position.x, y: position.y } }
        : node,
    ),
  };
}

/** Removes a Node and every Edge that starts or ends at it. */
export function withoutNode(draft: Draft, key: string): Draft {
  return {
    ...draft,
    nodes: draft.nodes.filter((node) => node.key !== key),
    edges: draft.edges.filter((edge) => edge.from !== key && edge.to !== key),
  };
}

export function withoutEdge(draft: Draft, id: string): Draft {
  return { ...draft, edges: draft.edges.filter((edge) => edge.id !== id) };
}

/** Replaces one Node's config. Its key, type, ports and canvas position are kept. */
export function withNodeConfig(
  draft: Draft,
  key: string,
  config: Record<string, unknown>,
): Draft {
  return {
    ...draft,
    nodes: draft.nodes.map((node) =>
      node.key === key ? { ...node, config } : node,
    ),
  };
}

/** True when the Node already has an Edge from its error port (the "continue on error" Edge). */
export function hasErrorEdge(draft: Draft, key: string): boolean {
  return draft.edges.some(
    (edge) => edge.from === key && edge.port === NODE_ERROR_PORT,
  );
}

export function withNode(draft: Draft, node: DraftNode): Draft {
  return { ...draft, nodes: [...draft.nodes, node] };
}

/**
 * Adds an Edge between two Nodes. Returns the draft unchanged for a self-loop or for an Edge
 * that already exists, because the server rejects both.
 */
export function withEdge(
  draft: Draft,
  edge: Omit<DraftEdge, "id">,
  id: string,
): Draft {
  if (edge.from === edge.to) return draft;
  const exists = draft.edges.some(
    (e) => e.from === edge.from && e.port === edge.port && e.to === edge.to,
  );
  if (exists) return draft;
  return { ...draft, edges: [...draft.edges, { id, ...edge }] };
}
