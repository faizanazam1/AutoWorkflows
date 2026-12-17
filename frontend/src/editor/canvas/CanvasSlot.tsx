/**
 * The canvas slot: the Draft (or a past Run's graph) as n8n-style tiles and Edges. "+" buttons on
 * ports, Edges and the empty canvas open the node picker; dragging a port onto empty canvas does
 * too. Everything that changes the graph goes through `store.commit`.
 */
import {
  Background,
  BackgroundVariant,
  type Connection,
  ControlButton,
  Controls,
  type Edge,
  type EdgeChange,
  type FinalConnectionState,
  MarkerType,
  MiniMap,
  type NodeChange,
  Panel,
  ReactFlow,
  ReactFlowProvider,
  useReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import "./canvas.css";
import {
  Grid3x3,
  Keyboard,
  Map as MapIcon,
  Plus,
  WandSparkles,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { cn } from "../../lib/cn";
import {
  type DraftFlowNode,
  highlightsFor,
  toFlowEdges,
  toFlowNodes,
  withEdge,
  withNodePosition,
  withoutNode,
} from "../graph";
import { withDefaultPositions } from "../layout";
import { categoryStyleFor } from "../nodeVisuals";
import { NodePicker } from "../picker/NodePicker";
import { CANVAS_NODE_TYPES, type CanvasNode } from "../registry";
import {
  useDisplayedGraph,
  useEditor,
  useEditorState,
} from "../store/EditorProvider";
import { type CanvasActions, CanvasActionsContext } from "./CanvasContext";
import { useCanvasUi, useCanvasUiState } from "./canvasUi";
import { DraftEdge } from "./DraftEdge";
import { ShortcutsDialog } from "./ShortcutsDialog";
import { useTidyUp } from "./tidy";
import {
  isTriggerFlowId,
  TRIGGER_NODE_PREFIX,
  useTriggerFlow,
} from "./triggerCards";

const EDGE_TYPES = { draftEdge: DraftEdge };
const GRID: [number, number] = [20, 20];
const ARROW_COLOR = "#8b90a0";

export function CanvasSlot() {
  return (
    <ReactFlowProvider>
      <Canvas />
    </ReactFlowProvider>
  );
}

function Canvas() {
  const { store, lookup } = useEditor();
  const ui = useCanvasUi();
  const { graph: storedGraph, readOnly } = useDisplayedGraph();
  // Nodes with no saved position (Starter workflows, imports) are laid out for display.
  const graph = useMemo(() => withDefaultPositions(storedGraph), [storedGraph]);
  const issues = useEditorState((state) => state.issues);
  const overlay = useEditorState((state) => state.overlay);
  const selection = useEditorState((state) => state.selection);
  const view = useEditorState((state) => state.view);
  const minimap = useCanvasUiState((state) => state.minimap);
  const snapToGrid = useCanvasUiState((state) => state.snapToGrid);
  const fitViewTick = useCanvasUiState((state) => state.fitViewTick);
  const { screenToFlowPosition, fitView } = useReactFlow<CanvasNode, Edge>();
  const tidyUp = useTidyUp();

  const highlights = useMemo(() => highlightsFor(issues), [issues]);
  const triggers = useTriggerFlow(graph, view);
  // The nodes are controlled, so the sizes React Flow measures are kept here and handed back on
  // the node. The minimap needs them.
  const [measured, setMeasured] = useState<
    Readonly<Record<string, { width: number; height: number }>>
  >({});
  const flowNodes = useMemo<CanvasNode[]>(
    () =>
      [
        ...toFlowNodes(graph, lookup, highlights, selection.nodeKeys, overlay),
        ...triggers.nodes,
      ].map((node) =>
        measured[node.id] ? { ...node, measured: measured[node.id] } : node,
      ),
    [
      graph,
      lookup,
      highlights,
      selection.nodeKeys,
      overlay,
      triggers.nodes,
      measured,
    ],
  );
  const flowEdges = useMemo<Edge[]>(() => {
    const selectedEdges = new Set(selection.edgeIds);
    const own = toFlowEdges(graph, highlights, overlay).map((edge) => ({
      ...edge,
      selected: selectedEdges.has(edge.id),
      markerEnd: {
        type: MarkerType.ArrowClosed,
        width: 14,
        height: 14,
        color: ARROW_COLOR,
      },
    }));
    return [...own, ...triggers.edges];
  }, [graph, highlights, overlay, selection.edgeIds, triggers.edges]);

  // Tidy up asks for the whole graph to be brought into view once the new positions are drawn.
  useEffect(() => {
    if (fitViewTick === 0) return;
    const handle = requestAnimationFrame(() =>
      fitView({ padding: 0.25, duration: 250, maxZoom: 1.1 }),
    );
    return () => cancelAnimationFrame(handle);
  }, [fitViewTick, fitView]);

  const actions = useMemo<CanvasActions>(
    () => ({
      readOnly,
      openPicker: (request) => {
        if (!readOnly) ui.openPicker(request);
      },
      deleteNode: (key) => {
        if (readOnly) return;
        store.commit(withoutNode(store.getState().draft, key));
      },
    }),
    [readOnly, ui, store],
  );

  const onNodesChange = useCallback(
    (changes: NodeChange<CanvasNode>[]) => {
      const sizes = changes.flatMap((change) =>
        change.type === "dimensions" && change.dimensions
          ? [[change.id, change.dimensions] as const]
          : [],
      );
      if (sizes.length > 0) {
        setMeasured((current) => {
          const next = { ...current };
          let changed = false;
          for (const [id, size] of sizes) {
            const have = current[id];
            if (have?.width !== size.width || have?.height !== size.height) {
              next[id] = { width: size.width, height: size.height };
              changed = true;
            }
          }
          return changed ? next : current;
        });
      }
      if (readOnly) return;
      let draft = store.getState().draft;
      let moved = false;
      const cardMoves: Record<string, { x: number; y: number }> = {};
      let cardMoved = false;
      const keys = new Set(draft.nodes.map((node) => node.key));
      const select = new Set(store.getState().selection.nodeKeys);
      let selectionChanged = false;
      for (const change of changes) {
        if (change.type === "position" && change.position) {
          if (change.id.startsWith(TRIGGER_NODE_PREFIX)) {
            cardMoves[change.id.slice(TRIGGER_NODE_PREFIX.length)] =
              change.position;
            cardMoved = true;
          } else if (keys.has(change.id)) {
            draft = withNodePosition(draft, change.id, change.position);
            moved = true;
          }
        } else if (change.type === "select" && keys.has(change.id)) {
          selectionChanged = true;
          if (change.selected) select.add(change.id);
          else select.delete(change.id);
        }
      }
      if (moved) store.commit(draft, { keepOverlay: true });
      if (cardMoved) {
        store.updateView({
          triggerPositions: {
            ...store.getState().view.triggerPositions,
            ...cardMoves,
          },
        });
      }
      if (selectionChanged) {
        store.select({
          nodeKeys: [...select],
          edgeIds: store.getState().selection.edgeIds,
        });
      }
    },
    [readOnly, store],
  );

  const onEdgesChange = useCallback(
    (changes: EdgeChange[]) => {
      if (readOnly) return;
      const ids = new Set(store.getState().draft.edges.map((edge) => edge.id));
      const select = new Set(store.getState().selection.edgeIds);
      let changed = false;
      for (const change of changes) {
        if (change.type === "select" && ids.has(change.id)) {
          changed = true;
          if (change.selected) select.add(change.id);
          else select.delete(change.id);
        }
      }
      if (changed) {
        store.select({
          nodeKeys: store.getState().selection.nodeKeys,
          edgeIds: [...select],
        });
      }
    },
    [readOnly, store],
  );

  const onConnect = useCallback(
    (connection: Connection) => {
      if (readOnly) return;
      if (
        !connection.source ||
        !connection.target ||
        !connection.sourceHandle
      ) {
        return;
      }
      // A Trigger card links to Root Nodes by itself: that is not a Draft Edge.
      if (isTriggerFlowId(connection.source)) return;
      store.commit(
        withEdge(
          store.getState().draft,
          {
            from: connection.source,
            port: connection.sourceHandle,
            to: connection.target,
          },
          crypto.randomUUID(),
        ),
      );
    },
    [readOnly, store],
  );

  const onConnectEnd = useCallback(
    (event: MouseEvent | TouchEvent, state: FinalConnectionState) => {
      if (readOnly || state.isValid || !state.fromNode) return;
      const point =
        "changedTouches" in event
          ? (event.changedTouches[0] as Touch)
          : (event as MouseEvent);
      const at = screenToFlowPosition({ x: point.clientX, y: point.clientY });
      const position = { x: Math.round(at.x - 60), y: Math.round(at.y - 32) };
      const from = state.fromNode.id;
      if (
        state.fromHandle?.type === "source" &&
        state.fromHandle.id &&
        !isTriggerFlowId(from)
      ) {
        ui.openPicker({
          source: { kind: "port", nodeKey: from, port: state.fromHandle.id },
          position,
        });
      } else {
        ui.openPicker({ source: { kind: "free" }, position });
      }
    },
    [readOnly, screenToFlowPosition, ui],
  );

  const empty = graph.nodes.length === 0;

  return (
    <CanvasActionsContext.Provider value={actions}>
      <div className="relative h-full w-full" data-slot="canvas">
        <ReactFlow<CanvasNode, Edge>
          nodes={flowNodes}
          edges={flowEdges}
          nodeTypes={CANVAS_NODE_TYPES}
          edgeTypes={EDGE_TYPES}
          // A focused Node (React Flow makes each one focusable) opens with Enter, as a double-click
          // does. A key on a button inside a tile is that button's own; only the Node's wrapper counts.
          onKeyDown={(event) => {
            if (event.key !== "Enter" || !(event.target instanceof HTMLElement))
              return;
            if (!event.target.classList.contains("react-flow__node")) return;
            const id = event.target.dataset.id;
            if (id && !isTriggerFlowId(id)) store.openNode(id);
          }}
          onNodesChange={onNodesChange}
          onEdgesChange={onEdgesChange}
          onConnect={onConnect}
          onConnectEnd={onConnectEnd}
          zoomOnDoubleClick={false}
          onNodeDoubleClick={(_, node) => {
            if (!isTriggerFlowId(node.id)) store.openNode(node.id);
          }}
          onNodeDragStart={() => store.beginGroup()}
          onNodeDragStop={() => store.endGroup()}
          nodesDraggable={!readOnly}
          nodesConnectable={!readOnly}
          edgesReconnectable={false}
          connectionRadius={44}
          deleteKeyCode={null}
          snapToGrid={snapToGrid}
          snapGrid={GRID}
          minZoom={0.2}
          maxZoom={2}
          proOptions={{ hideAttribution: true }}
          fitView
          fitViewOptions={{ padding: 0.3, maxZoom: 1.1 }}
        >
          <Background variant={BackgroundVariant.Dots} gap={20} size={1.4} />
          <Controls showInteractive={false} position="bottom-left">
            {!readOnly && (
              <ControlButton
                onClick={tidyUp}
                title="Tidy up"
                aria-label="Tidy up"
                className="aw-control"
              >
                <WandSparkles />
              </ControlButton>
            )}
            <ControlButton
              onClick={() => ui.setSnapToGrid(!snapToGrid)}
              title="Snap to grid"
              aria-label="Snap to grid"
              aria-pressed={snapToGrid}
              className={cn("aw-control", snapToGrid && "aw-control--on")}
            >
              <Grid3x3 />
            </ControlButton>
            <ControlButton
              onClick={() => ui.setMinimap(!minimap)}
              title="Minimap"
              aria-label="Minimap"
              aria-pressed={minimap}
              className={cn("aw-control", minimap && "aw-control--on")}
            >
              <MapIcon />
            </ControlButton>
            <ControlButton
              onClick={() => ui.setCheatSheet(true)}
              title="Keyboard shortcuts (?)"
              aria-label="Keyboard shortcuts"
              className="aw-control"
            >
              <Keyboard />
            </ControlButton>
          </Controls>
          {minimap && (
            <MiniMap<CanvasNode>
              pannable
              zoomable
              ariaLabel="Minimap"
              nodeStrokeWidth={0}
              nodeBorderRadius={6}
              nodeColor={(node) =>
                node.type === "draftNode"
                  ? categoryStyleFor((node as DraftFlowNode).data.type).color
                  : "#ff7a66"
              }
            />
          )}
          {!readOnly && (
            <Panel position="top-right">
              <button
                type="button"
                aria-label="Add a step"
                title="Add a step (N)"
                className="flex size-9 items-center justify-center rounded-lg border border-border bg-card text-foreground shadow-tile transition-colors hover:bg-accent focus-visible:ring-2 focus-visible:ring-ring"
                onClick={() => ui.openPicker({ source: { kind: "free" } })}
              >
                <Plus className="size-5" />
              </button>
            </Panel>
          )}
        </ReactFlow>
        {empty && !readOnly && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center">
            <button
              type="button"
              aria-label="Add first step"
              className="pointer-events-auto flex size-28 flex-col items-center justify-center gap-2 rounded-2xl border-2 border-dashed border-input bg-card/60 text-muted-foreground transition-colors hover:border-ring hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
              onClick={() => ui.openPicker({ source: { kind: "free" } })}
            >
              <Plus className="size-7" />
              <span className="text-xs font-medium">Add first step</span>
            </button>
          </div>
        )}
        <NodePicker />
        <ShortcutsDialog />
      </div>
    </CanvasActionsContext.Provider>
  );
}
