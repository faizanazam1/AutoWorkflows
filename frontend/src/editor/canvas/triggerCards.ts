/**
 * Trigger cards on the canvas. A card is not a Draft Node: it is drawn to the left of the Root
 * Nodes, with a visual link to each of them, and its position is kept in the view state.
 *
 * SEAM: nothing in the skeleton says where the cards come from. `useTriggerCards` returns the
 * Triggers of the open Workflow as card data; it returns none until ticket 05 (which owns the
 * Trigger queries) replaces its body. Everything else here (placement, links, dragging, tidy) is
 * done.
 */
import type { Edge } from "@xyflow/react";
import { useMemo } from "react";
import type { Draft } from "../../api/types";
import { nodePosition } from "../graph";
import type { EditorViewState } from "../seams";
import type { TriggerCardData, TriggerFlowNode } from "../triggers/TriggerCard";

const NO_CARDS: readonly TriggerCardData[] = [];

/** The Triggers of the open Workflow, as card data. Stable between calls. */
export function useTriggerCards(): readonly TriggerCardData[] {
  return NO_CARDS;
}

export const TRIGGER_NODE_PREFIX = "trigger:";
export const TRIGGER_EDGE_PREFIX = "trigger-link:";
export const CARD_WIDTH = 176;
const CARD_GAP = 72;
const CARD_ROW = 84;

export function isTriggerFlowId(id: string): boolean {
  return (
    id.startsWith(TRIGGER_NODE_PREFIX) || id.startsWith(TRIGGER_EDGE_PREFIX)
  );
}

/** The Nodes with no Edge arriving: where a Trigger starts the Workflow. */
export function rootNodeKeys(draft: Draft): string[] {
  const targets = new Set(draft.edges.map((edge) => edge.to));
  return draft.nodes.map((n) => n.key).filter((key) => !targets.has(key));
}

/** Where cards with no saved position go: a column left of the Root Nodes, centred on them. */
export function defaultCardPositions(
  draft: Draft,
  cards: readonly TriggerCardData[],
): Record<string, { x: number; y: number }> {
  const roots = new Set(rootNodeKeys(draft));
  const at = draft.nodes
    .map((node, index) => ({ node, p: nodePosition(node, index) }))
    .filter(({ node }) => roots.has(node.key))
    .map(({ p }) => p);
  const x =
    (at.length > 0 ? Math.min(...at.map((p) => p.x)) : 360) -
    CARD_WIDTH -
    CARD_GAP;
  const centre =
    at.length > 0
      ? (Math.min(...at.map((p) => p.y)) + Math.max(...at.map((p) => p.y))) /
          2 +
        20
      : 220;
  const top = centre - ((cards.length - 1) * CARD_ROW) / 2;
  const out: Record<string, { x: number; y: number }> = {};
  cards.forEach((card, index) => {
    out[card.triggerId] = { x: x, y: top + index * CARD_ROW };
  });
  return out;
}

export function toTriggerFlowNodes(
  draft: Draft,
  cards: readonly TriggerCardData[],
  view: EditorViewState,
): TriggerFlowNode[] {
  const fallback = defaultCardPositions(draft, cards);
  return cards.map((card) => ({
    id: `${TRIGGER_NODE_PREFIX}${card.triggerId}`,
    type: "triggerCard",
    position:
      view.triggerPositions[card.triggerId] ??
      (fallback[card.triggerId] as { x: number; y: number }),
    data: card,
    deletable: false,
  }));
}

/** The visual links from each card to each Root Node. They are not Draft Edges. */
export function toTriggerFlowEdges(
  draft: Draft,
  cards: readonly TriggerCardData[],
): Edge[] {
  const roots = rootNodeKeys(draft);
  return cards.flatMap((card) =>
    roots.map((root) => ({
      id: `${TRIGGER_EDGE_PREFIX}${card.triggerId}:${root}`,
      source: `${TRIGGER_NODE_PREFIX}${card.triggerId}`,
      sourceHandle: "main",
      target: root,
      targetHandle: "in",
      selectable: false,
      deletable: false,
      focusable: false,
      className: "aw-edge--trigger",
    })),
  );
}

/** A hook for the canvas: the card nodes and links for the current graph. */
export function useTriggerFlow(
  draft: Draft,
  view: EditorViewState,
): { nodes: TriggerFlowNode[]; edges: Edge[] } {
  const cards = useTriggerCards();
  return useMemo(
    () => ({
      nodes: toTriggerFlowNodes(draft, cards, view),
      edges: toTriggerFlowEdges(draft, cards),
    }),
    [draft, cards, view],
  );
}
