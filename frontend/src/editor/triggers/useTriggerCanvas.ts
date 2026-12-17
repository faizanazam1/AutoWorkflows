import type { Edge } from "@xyflow/react";
import { useCallback, useMemo } from "react";
import { useTriggersQuery } from "../../api/queries/triggers";
import {
  useDisplayedGraph,
  useEditor,
  useEditorState,
} from "../store/EditorProvider";
import { cardKindOf, summaryOf } from "./summaries";
import type { TriggerFlowNode } from "./TriggerCard";

/** The id of the always-present manual card (it is not a stored Trigger). */
export const MANUAL_CARD_ID = "manual";
/** Flow node ids of Trigger cards start with this, so they never clash with a Draft Node key. */
export const TRIGGER_NODE_PREFIX = "trigger:";

const CARD_WIDTH = 256;
/** The manual card is taller (it holds Add trigger), so the others start below it. */
const MANUAL_HEIGHT = 150;
const CARD_GAP = 92;
const GAP_X = 90;

export interface TriggerCanvas {
  /** Trigger cards for the canvas to add to its nodes. Never part of the Draft. */
  nodes: TriggerFlowNode[];
  /** Dashed visual links from each card to the Root Nodes (Nodes nothing connects to). */
  edges: Edge[];
  /** Call when a card is dragged: remembers its position in the editor's view state. */
  onPositionChange: (
    nodeId: string,
    position: { x: number; y: number },
  ) => void;
}

/**
 * The Trigger cards of the open Workflow as React Flow nodes and edges, for the canvas to render.
 * They sit to the left of the Root Nodes unless the user moved them; their positions are kept in
 * the view state (browser), never in the Draft. The manual card is always first.
 */
export function useTriggerCanvas(): TriggerCanvas {
  const { store, workflowId } = useEditor();
  const { graph } = useDisplayedGraph();
  const positions = useEditorState((state) => state.view.triggerPositions);
  const triggers = useTriggersQuery(workflowId);

  const items = triggers.data?.items;
  const roots = useMemo(() => {
    const targets = new Set(graph.edges.map((edge) => edge.to));
    return graph.nodes.filter((node) => !targets.has(node.key));
  }, [graph]);

  const nodes = useMemo(() => {
    const rootX =
      roots.length > 0
        ? Math.min(...roots.map((node) => node.ui?.x ?? 80))
        : 80;
    const topY =
      roots.length > 0
        ? Math.min(...roots.map((node) => node.ui?.y ?? 80))
        : 80;
    const baseX = rootX - CARD_WIDTH - GAP_X;
    const cards: TriggerFlowNode[] = [];
    const place = (id: string, index: number) =>
      positions[id] ?? {
        x: baseX,
        y: index === 0 ? topY : topY + MANUAL_HEIGHT + (index - 1) * CARD_GAP,
      };

    cards.push({
      id: `${TRIGGER_NODE_PREFIX}${MANUAL_CARD_ID}`,
      type: "triggerCard",
      position: place(MANUAL_CARD_ID, 0),
      data: {
        triggerId: MANUAL_CARD_ID,
        kind: "manual",
        summary: "Start the published workflow by hand",
        enabled: true,
        trigger: null,
      },
    });
    for (const [index, trigger] of (items ?? []).entries()) {
      cards.push({
        id: `${TRIGGER_NODE_PREFIX}${trigger.id}`,
        type: "triggerCard",
        position: place(trigger.id, index + 1),
        data: {
          triggerId: trigger.id,
          kind: cardKindOf(trigger.kind),
          summary: summaryOf(trigger),
          enabled: trigger.disabled_reason === null,
          disabledReason: trigger.disabled_reason,
          trigger,
        },
      });
    }
    return cards;
  }, [items, positions, roots]);

  const edges = useMemo(
    () =>
      nodes.flatMap((card) =>
        roots.map<Edge>((root) => ({
          id: `trigger-edge:${card.data.triggerId}:${root.key}`,
          source: card.id,
          sourceHandle: "main",
          target: root.key,
          targetHandle: "in",
          selectable: false,
          deletable: false,
          focusable: false,
          className: "aw-edge--trigger",
          style: {
            strokeDasharray: "5 4",
            opacity: card.data.enabled ? 0.9 : 0.4,
          },
        })),
      ),
    [nodes, roots],
  );

  const onPositionChange = useCallback(
    (nodeId: string, position: { x: number; y: number }) => {
      if (!nodeId.startsWith(TRIGGER_NODE_PREFIX)) return;
      const id = nodeId.slice(TRIGGER_NODE_PREFIX.length);
      store.updateView({
        triggerPositions: {
          ...store.getState().view.triggerPositions,
          [id]: position,
        },
      });
    },
    [store],
  );

  return { nodes, edges, onPositionChange };
}
