import {
  Background,
  type Edge,
  Handle,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useMemo } from "react";
import type { Draft, DraftNode } from "../api/types";
import { categoryStyleFor, visualFor } from "../editor/nodeVisuals";
import { useTheme } from "../theme";

interface PlainNodeData extends Record<string, unknown> {
  label: string;
  type: string;
}

function PlainNode({ data }: NodeProps<Node<PlainNodeData>>) {
  const Icon = visualFor(data.type).icon;
  const color = categoryStyleFor(data.type).color;
  return (
    <div
      className="flex max-w-44 items-center gap-2 rounded-md border bg-card px-2.5 py-1.5 text-xs text-foreground shadow-sm"
      style={{ borderColor: color }}
    >
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <Icon className="size-3.5 shrink-0" style={{ color }} />
      <span className="truncate">{data.label}</span>
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </div>
  );
}

// Defined once, outside the component, so React Flow does not rebuild its node types each render.
const NODE_TYPES = { plain: PlainNode };

/**
 * Lays out a graph for display only. Nodes keep the position the editor stored (`ui`) when every
 * Node has one. Otherwise each Node goes one column further along from the Nodes it follows.
 */
export function layoutGraph(draft: Draft): {
  nodes: Node<PlainNodeData>[];
  edges: Edge[];
} {
  const keys = new Set(draft.nodes.map((node) => node.key));
  const edges = draft.edges.filter(
    (edge) => keys.has(edge.from) && keys.has(edge.to),
  );
  const stored = draft.nodes.every(
    (node) => node.ui && Number.isFinite(node.ui.x),
  );

  const depth = new Map<string, number>(
    draft.nodes.map((node) => [node.key, 0]),
  );
  // Longest path from the start, relaxed once per Node so a loop cannot run forever.
  for (let pass = 0; pass < draft.nodes.length; pass += 1) {
    for (const edge of edges) {
      const next = (depth.get(edge.from) ?? 0) + 1;
      if (next > (depth.get(edge.to) ?? 0) && next < draft.nodes.length) {
        depth.set(edge.to, next);
      }
    }
  }
  const rowInColumn = new Map<number, number>();
  const nodes = draft.nodes.map((node: DraftNode) => {
    const column = depth.get(node.key) ?? 0;
    const row = rowInColumn.get(column) ?? 0;
    rowInColumn.set(column, row + 1);
    const position = stored
      ? { x: node.ui?.x ?? 0, y: node.ui?.y ?? 0 }
      : { x: column * 200, y: row * 90 };
    return {
      id: node.key,
      type: "plain",
      position,
      data: { label: node.name ?? node.key, type: node.type },
      draggable: false,
      selectable: false,
    };
  });
  const flowEdges: Edge[] = edges.map((edge) => ({
    id: edge.id,
    source: edge.from,
    target: edge.to,
    label: edge.port !== "main" ? edge.port : undefined,
    selectable: false,
  }));
  return { nodes, edges: flowEdges };
}

/** A read-only picture of one published graph: no dragging, connecting or selecting. */
export function VersionGraph({
  draft,
  label,
}: {
  draft: Draft;
  label: string;
}) {
  const { resolved } = useTheme();
  const graph = useMemo(() => layoutGraph(draft), [draft]);
  return (
    <div
      role="img"
      aria-label={label}
      className="h-64 overflow-hidden rounded-lg border border-border bg-background"
    >
      <ReactFlow
        nodes={graph.nodes}
        edges={graph.edges}
        nodeTypes={NODE_TYPES}
        colorMode={resolved}
        nodesDraggable={false}
        nodesConnectable={false}
        elementsSelectable={false}
        panOnDrag={false}
        zoomOnScroll={false}
        zoomOnDoubleClick={false}
        preventScrolling={false}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        proOptions={{ hideAttribution: true }}
        minZoom={0.3}
        maxZoom={1.5}
      >
        <Background gap={20} size={1} />
      </ReactFlow>
    </div>
  );
}
