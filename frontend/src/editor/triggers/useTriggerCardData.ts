import { useMemo } from "react";
import { useTriggersQuery } from "../../api/queries/triggers";
import { useEditor } from "../store/EditorProvider";
import { cardKindOf, summaryOf } from "./summaries";
import type { TriggerCardData } from "./TriggerCard";

/** The id of the always-present manual card (it is not a stored Trigger). */
export const MANUAL_CARD_ID = "manual";

/**
 * The Triggers of the open Workflow as card data, the manual card first. The canvas places the
 * cards, draws their links and keeps their positions; this only says what the cards are.
 */
export function useTriggerCardData(): readonly TriggerCardData[] {
  const { workflowId } = useEditor();
  const items = useTriggersQuery(workflowId).data?.items;
  return useMemo(() => {
    const cards: TriggerCardData[] = [
      {
        triggerId: MANUAL_CARD_ID,
        kind: "manual",
        summary: "Start the published workflow by hand",
        enabled: true,
        trigger: null,
      },
    ];
    for (const trigger of items ?? []) {
      cards.push({
        triggerId: trigger.id,
        kind: cardKindOf(trigger.kind),
        summary: summaryOf(trigger),
        enabled: trigger.disabled_reason === null,
        disabledReason: trigger.disabled_reason,
        trigger,
      });
    }
    return cards;
  }, [items]);
}
