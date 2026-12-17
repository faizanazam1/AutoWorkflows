/**
 * Adding a Node from the picker: where it goes and how it is wired. Pure: the Draft is never
 * mutated, the caller commits the result.
 *
 * A request says where the "+" came from:
 *  - `port`: an output port (or the `error` port) of a Node. The new Node is connected to it.
 *  - `edge`: an Edge. The new Node is inserted in the middle and the Edge is split in two.
 *  - `free`: the empty canvas, a Trigger card or the toolbar. The new Node is not connected.
 */
import type { Draft, DraftNode, NodeTypeInfo } from "../api/types";
import {
  defaultPosition,
  NODE_ERROR_PORT,
  nextNodeKey,
  nodePosition,
  withEdge,
  withNode,
  withoutEdge,
} from "./graph";

export type AddSource =
  | { kind: "port"; nodeKey: string; port: string }
  | { kind: "edge"; edgeId: string }
  | { kind: "free" };

export interface AddRequest {
  source: AddSource;
  /** Where the new Node's top-left goes (canvas coordinates). Omitted: chosen from the source. */
  position?: { x: number; y: number };
}

/** The horizontal distance between a Node and the next one in a row. */
export const COLUMN_PITCH = 220;
/** The vertical distance between Nodes stacked in a column. */
export const ROW_PITCH = 130;
/** Where the first Node of an empty Draft goes. Trigger cards sit to its left. */
export const FIRST_NODE_POSITION = { x: 360, y: 200 };

type Point = { x: number; y: number };

function positions(draft: Draft): Map<string, Point> {
  return new Map(
    draft.nodes.map((node, index) => [node.key, nodePosition(node, index)]),
  );
}

function occupied(
  draft: Draft,
  point: Point,
  ignore: ReadonlySet<string> = new Set(),
): boolean {
  return draft.nodes.some((node, index) => {
    if (ignore.has(node.key)) return false;
    const at = nodePosition(node, index);
    return (
      Math.abs(at.x - point.x) < COLUMN_PITCH - 40 &&
      Math.abs(at.y - point.y) < ROW_PITCH - 30
    );
  });
}

/** Moves a point down until no Node sits on it. */
function clearOf(
  draft: Draft,
  point: Point,
  ignore?: ReadonlySet<string>,
): Point {
  let candidate = point;
  for (
    let guard = 0;
    guard < 200 && occupied(draft, candidate, ignore);
    guard++
  ) {
    candidate = { x: candidate.x, y: candidate.y + ROW_PITCH };
  }
  return candidate;
}

/** The port an inserted Node continues from: the first one it declares. */
export function firstPort(info: NodeTypeInfo): string {
  return info.ports[0] ?? "main";
}

/** Every Node that can be reached by following Edges from `key` (not including `key`). */
function descendants(draft: Draft, key: string): Set<string> {
  const seen = new Set<string>();
  const stack = [key];
  while (stack.length > 0) {
    const current = stack.pop() as string;
    for (const edge of draft.edges) {
      if (edge.from === current && !seen.has(edge.to)) {
        seen.add(edge.to);
        stack.push(edge.to);
      }
    }
  }
  return seen;
}

function shifted(draft: Draft, keys: ReadonlySet<string>, dx: number): Draft {
  if (dx === 0) return draft;
  const at = positions(draft);
  return {
    ...draft,
    nodes: draft.nodes.map((node) => {
      if (!keys.has(node.key)) return node;
      const p = at.get(node.key) as Point;
      return { ...node, ui: { ...node.ui, x: p.x + dx, y: p.y } };
    }),
  };
}

function newNode(draft: Draft, info: NodeTypeInfo, position: Point): DraftNode {
  return {
    key: nextNodeKey(
      info.type,
      draft.nodes.map((node) => node.key),
    ),
    type: info.type,
    type_version: info.type_version,
    config: {},
    ui: { x: Math.round(position.x), y: Math.round(position.y) },
  };
}

export interface AddResult {
  draft: Draft;
  /** The key of the Node that was added. */
  key: string;
}

/**
 * Adds a Node of type `info` as the request says. `edgeId` makes Edge ids, so the caller (and
 * the tests) choose them. Returns the Draft unchanged and an empty key when the source no longer
 * exists.
 */
export function addNodeToDraft(
  draft: Draft,
  info: NodeTypeInfo,
  request: AddRequest,
  edgeId: () => string,
  portsOf: (node: DraftNode) => readonly string[] = () => [],
): AddResult {
  const { source } = request;

  if (source.kind === "edge") {
    const edge = draft.edges.find(
      (candidate) => candidate.id === source.edgeId,
    );
    const from = edge && draft.nodes.find((n) => n.key === edge.from);
    const to = edge && draft.nodes.find((n) => n.key === edge.to);
    if (!edge || !from || !to) return { draft, key: "" };
    const at = positions(draft);
    const a = at.get(from.key) as Point;
    const b = at.get(to.key) as Point;
    // Make room: the Nodes after the Edge move right if the gap is too small for a new tile.
    const needed = 2 * COLUMN_PITCH - (b.x - a.x);
    const moved =
      needed > 0
        ? shifted(
            draft,
            new Set([to.key, ...descendants(draft, to.key)]),
            needed,
          )
        : draft;
    const bx = b.x + Math.max(needed, 0);
    const position = request.position ?? {
      x: (a.x + bx) / 2,
      y: (a.y + b.y) / 2,
    };
    const node = newNode(moved, info, position);
    let next = withoutEdge(withNode(moved, node), edge.id);
    next = withEdge(
      next,
      { from: edge.from, port: edge.port, to: node.key },
      edgeId(),
    );
    next = withEdge(
      next,
      { from: node.key, port: firstPort(info), to: edge.to },
      edgeId(),
    );
    return { draft: next, key: node.key };
  }

  if (source.kind === "port") {
    const from = draft.nodes.find((n) => n.key === source.nodeKey);
    if (!from) return { draft, key: "" };
    const at = positions(draft).get(from.key) as Point;
    let position = request.position;
    if (!position) {
      const ports = portsOf(from).filter((port) => port !== NODE_ERROR_PORT);
      const index = ports.indexOf(source.port);
      const count = Math.max(ports.length, 1);
      const dy =
        source.port === NODE_ERROR_PORT
          ? ROW_PITCH
          : index >= 0 && count > 1
            ? (index - (count - 1) / 2) * ROW_PITCH
            : 0;
      position = clearOf(draft, { x: at.x + COLUMN_PITCH, y: at.y + dy });
    }
    const node = newNode(draft, info, position);
    const next = withEdge(
      withNode(draft, node),
      { from: from.key, port: source.port, to: node.key },
      edgeId(),
    );
    return { draft: next, key: node.key };
  }

  const position =
    request.position ??
    clearOf(
      draft,
      draft.nodes.length === 0
        ? FIRST_NODE_POSITION
        : defaultPosition(draft.nodes.length),
    );
  const node = newNode(draft, info, position);
  return { draft: withNode(draft, node), key: node.key };
}
