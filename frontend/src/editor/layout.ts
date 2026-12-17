/**
 * "Tidy up": lays the graph out left to right with no overlapping tiles. Pure: returns a new
 * Draft with new `ui` positions, nothing else changes.
 */
import dagre from "@dagrejs/dagre";
import type { Draft } from "../api/types";
import { nodePosition } from "./graph";

/** The footprint of a tile with its name underneath, with a margin. */
export const TILE_BOX = { width: 140, height: 120 };
const NODE_GAP = 50;
const RANK_GAP = 90;

export function tidyLayout(draft: Draft): Draft {
  if (draft.nodes.length === 0) return draft;
  const graph = new dagre.graphlib.Graph();
  graph.setGraph({
    rankdir: "LR",
    nodesep: NODE_GAP,
    ranksep: RANK_GAP,
    marginx: 0,
    marginy: 0,
  });
  graph.setDefaultEdgeLabel(() => ({}));
  for (const node of draft.nodes) {
    graph.setNode(node.key, { ...TILE_BOX });
  }
  for (const edge of draft.edges) {
    if (edge.from !== edge.to) graph.setEdge(edge.from, edge.to);
  }
  dagre.layout(graph);

  // Keep the graph where it was: its top-left corner stays put.
  const before = draft.nodes.map((node, index) => nodePosition(node, index));
  const originX = Math.min(...before.map((p) => p.x));
  const originY = Math.min(...before.map((p) => p.y));
  const placed = draft.nodes.map((node) => {
    const at = graph.node(node.key);
    return { x: at.x - TILE_BOX.width / 2, y: at.y - TILE_BOX.height / 2 };
  });
  const minX = Math.min(...placed.map((p) => p.x));
  const minY = Math.min(...placed.map((p) => p.y));
  return {
    ...draft,
    nodes: draft.nodes.map((node, index) => {
      const p = placed[index] as { x: number; y: number };
      return {
        ...node,
        ui: {
          ...node.ui,
          x: Math.round(originX + p.x - minX),
          y: Math.round(originY + p.y - minY),
        },
      };
    }),
  };
}

/**
 * The Draft with a laid-out position for every Node that has none (Starter workflows and imported
 * files carry no positions). Nodes that already have a position keep it. Display only: the saved
 * Draft is not changed until the user edits it.
 */
export function withDefaultPositions(draft: Draft): Draft {
  const missing = draft.nodes.filter(
    (node) =>
      !(typeof node.ui?.x === "number" && typeof node.ui?.y === "number"),
  );
  if (missing.length === 0) return draft;
  const laidOut = tidyLayout({
    ...draft,
    nodes: draft.nodes.map((node) =>
      missing.includes(node) ? { ...node, ui: undefined } : node,
    ),
  });
  const missingKeys = new Set(missing.map((node) => node.key));
  return {
    ...draft,
    nodes: draft.nodes.map((node, index) =>
      missingKeys.has(node.key) ? (laidOut.nodes[index] as typeof node) : node,
    ),
  };
}
