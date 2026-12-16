/**
 * The `triggerCard` canvas kind: a Trigger shown as a card to the left of the Root Nodes.
 * PLACEHOLDER for ticket 05, which replaces this file's body (keep the export name `TriggerCard`
 * and the `TriggerFlowNode` type) and adds the Trigger editors and queries in this directory.
 *
 * A Trigger card is not a Draft Node: it never appears in the Draft's graph. Nothing creates one
 * yet, so this placeholder is only drawn once ticket 05 adds cards to the canvas.
 */
import { Handle, type Node, type NodeProps, Position } from "@xyflow/react";
import { triggerVisualFor } from "../nodeVisuals";

export interface TriggerCardData extends Record<string, unknown> {
  triggerId: string;
  /** webhook, schedule, polling or manual. */
  kind: string;
  /** One line: the webhook path, the cron in words, the poll URL. */
  summary: string;
  enabled: boolean;
}

export type TriggerFlowNode = Node<TriggerCardData, "triggerCard">;

export function TriggerCard({ data }: NodeProps<TriggerFlowNode>) {
  const visual = triggerVisualFor(data.kind);
  const Icon = visual.icon;
  return (
    <div
      className="flex w-44 items-center gap-2.5 rounded-xl border border-border bg-card p-2.5 shadow-tile"
      data-trigger-id={data.triggerId}
    >
      <span
        className="flex size-8 shrink-0 items-center justify-center rounded-lg"
        style={{
          color: visual.color,
          backgroundColor: `color-mix(in oklab, ${visual.color} 16%, transparent)`,
        }}
      >
        <Icon className="size-4" aria-hidden />
      </span>
      <span className="min-w-0">
        <span className="block truncate text-xs font-medium">
          {visual.label}
        </span>
        <span className="block truncate text-[11px] text-muted-foreground">
          {data.summary}
        </span>
      </span>
      <Handle
        type="source"
        position={Position.Right}
        id="main"
        className="!size-2.5 !border-2 !border-card !bg-muted-foreground"
      />
    </div>
  );
}
