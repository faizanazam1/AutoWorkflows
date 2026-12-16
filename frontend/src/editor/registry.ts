/**
 * The node-type registry: the canvas node kinds React Flow can draw. Each kind is imported from
 * the directory of the ticket that owns it, so the owners edit their own file and one line here.
 *
 * - `draftNode`: a Node of the Draft (ticket 04, editor/canvas/).
 * - `triggerCard`: a Trigger shown as a card, not part of the Draft (ticket 05, editor/triggers/).
 */

import { DraftNodeTile } from "./canvas/DraftNodeTile";
import type { DraftFlowNode } from "./graph";
import { TriggerCard, type TriggerFlowNode } from "./triggers/TriggerCard";

export const CANVAS_NODE_TYPES = {
  draftNode: DraftNodeTile,
  triggerCard: TriggerCard,
};

export type CanvasNodeKind = keyof typeof CANVAS_NODE_TYPES;

/** Every kind of canvas node the registry draws. */
export type CanvasNode = DraftFlowNode | TriggerFlowNode;
