/**
 * The canvas slot. PLACEHOLDER for ticket 04, which replaces this file's body and may add files
 * in this directory. It already does the whole editing job through the draft store: draw the
 * Draft (or the Run overlay's graph), add, move, connect, disconnect and delete Nodes, select, and
 * report "node opened" on double-click. The plain "Add node" control below is what ticket 04's
 * "+" and picker replace.
 */
import {
  Background,
  BackgroundVariant,
  type Connection,
  Controls,
  type EdgeChange,
  type NodeChange,
  ReactFlow,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import "./canvas.css";
import { Plus } from "lucide-react";
import { useMemo, useState } from "react";
import type { NodeTypeInfo } from "../../api/types";
import { Button } from "../../components/ui/button";
import { NativeSelect } from "../../components/ui/native-select";
import {
  type DraftFlowNode,
  defaultPosition,
  highlightsFor,
  nextNodeKey,
  toFlowEdges,
  toFlowNodes,
  withEdge,
  withNode,
  withNodePosition,
  withoutEdge,
  withoutNode,
} from "../graph";
import { CANVAS_NODE_TYPES } from "../registry";
import {
  typeChoice,
  useDisplayedGraph,
  useEditor,
  useEditorState,
} from "../store/EditorProvider";

export function CanvasSlot() {
  const { store, lookup, nodeTypes } = useEditor();
  const { graph, readOnly } = useDisplayedGraph();
  const issues = useEditorState((state) => state.issues);
  const overlay = useEditorState((state) => state.overlay);
  const selection = useEditorState((state) => state.selection);

  const highlights = useMemo(() => highlightsFor(issues), [issues]);
  const flowNodes = useMemo(
    () => toFlowNodes(graph, lookup, highlights, selection.nodeKeys, overlay),
    [graph, lookup, highlights, selection.nodeKeys, overlay],
  );
  const flowEdges = useMemo(
    () => toFlowEdges(graph, highlights, overlay),
    [graph, highlights, overlay],
  );

  function onNodesChange(changes: NodeChange<DraftFlowNode>[]) {
    if (readOnly) return;
    for (const change of changes) {
      const draft = store.getState().draft;
      if (change.type === "position" && change.position) {
        store.commit(withNodePosition(draft, change.id, change.position), {
          keepOverlay: true,
        });
      } else if (change.type === "remove") {
        store.commit(withoutNode(draft, change.id));
      } else if (change.type === "select") {
        const current = store.getState().selection.nodeKeys;
        store.select({
          nodeKeys: change.selected
            ? [...current.filter((key) => key !== change.id), change.id]
            : current.filter((key) => key !== change.id),
        });
      }
    }
  }

  function onEdgesChange(changes: EdgeChange[]) {
    if (readOnly) return;
    for (const change of changes) {
      if (change.type === "remove") {
        store.commit(withoutEdge(store.getState().draft, change.id));
      }
    }
  }

  function onConnect(connection: Connection) {
    if (readOnly) return;
    if (!connection.source || !connection.target || !connection.sourceHandle) {
      return;
    }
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
  }

  return (
    <div className="relative h-full w-full" data-slot="canvas">
      <ReactFlow
        nodes={flowNodes}
        edges={flowEdges}
        nodeTypes={CANVAS_NODE_TYPES}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        onConnect={onConnect}
        onNodeDoubleClick={(_, node) => store.openNode(node.id)}
        onNodeDragStart={() => store.beginGroup()}
        onNodeDragStop={() => store.endGroup()}
        nodesDraggable={!readOnly}
        nodesConnectable={!readOnly}
        deleteKeyCode={readOnly ? null : ["Backspace", "Delete"]}
        proOptions={{ hideAttribution: true }}
        fitView
      >
        <Background variant={BackgroundVariant.Dots} gap={20} size={1.4} />
        <Controls showInteractive={false} />
      </ReactFlow>
      {!readOnly && <AddNodeControl nodeTypes={nodeTypes} />}
    </div>
  );
}

/** Stand-in for the picker: choose a Node type and add it, unconnected. */
function AddNodeControl({ nodeTypes }: { nodeTypes: readonly NodeTypeInfo[] }) {
  const { store } = useEditor();
  const [chosen, setChosen] = useState(() =>
    nodeTypes[0] ? typeChoice(nodeTypes[0]) : "",
  );

  function addNode() {
    const info = nodeTypes.find(
      (candidate) => typeChoice(candidate) === chosen,
    );
    if (!info) return;
    const draft = store.getState().draft;
    const key = nextNodeKey(
      info.type,
      draft.nodes.map((node) => node.key),
    );
    const position = defaultPosition(draft.nodes.length);
    store.commit(
      withNode(draft, {
        key,
        type: info.type,
        type_version: info.type_version,
        config: {},
        ui: { x: position.x, y: position.y },
      }),
      { selection: { nodeKeys: [key] } },
    );
  }

  return (
    <div className="absolute top-3 left-3 z-10 flex items-center gap-2 rounded-lg border border-border bg-card p-1.5 shadow-tile">
      <NativeSelect
        aria-label="Node type"
        className="h-7 w-44 text-xs"
        value={chosen}
        onChange={(event) => setChosen(event.target.value)}
      >
        {nodeTypes.map((info) => (
          <option key={typeChoice(info)} value={typeChoice(info)}>
            {info.type} v{info.type_version}
          </option>
        ))}
      </NativeSelect>
      <Button size="sm" onClick={addNode} disabled={nodeTypes.length === 0}>
        <Plus /> Add node
      </Button>
    </div>
  );
}
