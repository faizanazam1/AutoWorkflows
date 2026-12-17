/**
 * The `triggerCard` canvas kind: a Trigger shown as a card to the left of the Root Nodes (icon,
 * kind, one-line summary, enable switch, and a badge with the reason when it disabled itself).
 *
 * A Trigger card is not a Draft Node: it never appears in the Draft's graph. `useTriggerCanvas`
 * (this directory) builds the cards for the canvas; clicking a card opens its editor. The manual
 * card is always there: it starts a published Workflow by hand, and carries "Add trigger".
 */
import { Handle, type Node, type NodeProps, Position } from "@xyflow/react";
import { Play } from "lucide-react";
import { useState } from "react";
import { useUpdateTrigger } from "../../api/queries/triggers";
import type { Trigger } from "../../api/triggers";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { Switch } from "../../components/ui/switch";
import { Hint } from "../../components/ui/tooltip";
import { cn } from "../../lib/cn";
import { triggerVisualFor } from "../nodeVisuals";
import { useEditor } from "../store/EditorProvider";
import { AddTriggerMenu } from "./AddTriggerMenu";
import { ManualRunDialog } from "./ManualRunDialog";
import { humanReason } from "./summaries";
import { TriggerDialog } from "./TriggerEditors";

export interface TriggerCardData extends Record<string, unknown> {
  triggerId: string;
  /** webhook, schedule, polling or manual. */
  kind: string;
  /** One line: the webhook path, the cron in words, the poll URL. */
  summary: string;
  enabled: boolean;
  /** Why the Trigger switched itself off, when it did. */
  disabledReason?: string | null;
  /** The stored Trigger, or null for the manual card. */
  trigger: Trigger | null;
}

export type TriggerFlowNode = Node<TriggerCardData, "triggerCard">;

export function TriggerCard({ data, selected }: NodeProps<TriggerFlowNode>) {
  const { workflowId, workflow } = useEditor();
  const visual = triggerVisualFor(data.kind);
  const Icon = visual.icon;
  const manual = data.kind === "manual";
  const [editing, setEditing] = useState(false);
  const [running, setRunning] = useState(false);
  const update = useUpdateTrigger(workflowId);
  const disabledReason = data.disabledReason ?? null;
  const disabled = !manual && !data.enabled;
  const trigger = data.trigger;
  // Only a Trigger that switched itself off can be switched on again: saving it as it is turns a
  // polling Trigger back on. The API has no way to pause a healthy one (the Workflow's own switch does).
  const canSwitch = disabled && trigger !== null && trigger.kind === "poll";

  function open() {
    if (manual) setRunning(true);
    else setEditing(true);
  }

  return (
    <div
      className={cn(
        "w-64 rounded-xl border bg-card shadow-tile transition-colors",
        selected ? "border-ring" : "border-border",
        disabled && "opacity-80",
      )}
      data-trigger-id={data.triggerId}
      data-trigger-kind={data.kind}
      data-disabled={disabled ? "true" : undefined}
    >
      <div className="flex items-center gap-2.5 p-2.5">
        <button
          type="button"
          className="nodrag flex min-w-0 flex-1 items-center gap-2.5 rounded-md text-left outline-none focus-visible:ring-2 focus-visible:ring-ring"
          aria-label={manual ? "Run manually" : `Edit ${visual.label} trigger`}
          onClick={open}
        >
          <span
            className="flex size-9 shrink-0 items-center justify-center rounded-lg"
            style={{
              color: visual.color,
              backgroundColor: `color-mix(in oklab, ${visual.color} 16%, transparent)`,
            }}
          >
            <Icon className="size-[18px]" aria-hidden />
          </span>
          <span className="min-w-0">
            <span className="block truncate text-sm font-medium">
              {visual.label}
            </span>
            <span
              className="block truncate text-xs text-muted-foreground"
              title={data.summary}
            >
              {data.summary}
            </span>
          </span>
        </button>
        {manual ? (
          <Button
            size="sm"
            className="nodrag shrink-0"
            onClick={() => setRunning(true)}
          >
            <Play /> Run
          </Button>
        ) : (
          <Hint
            label={
              canSwitch
                ? "Turn this trigger back on"
                : "A trigger runs while the workflow is enabled. Use the workflow's switch to pause it."
            }
          >
            <span className="nodrag">
              <Switch
                aria-label={`${visual.label} trigger enabled`}
                checked={data.enabled}
                disabled={!canSwitch || update.isPending}
                onCheckedChange={() =>
                  trigger &&
                  update.mutate({ id: trigger.id, config: trigger.config })
                }
              />
            </span>
          </Hint>
        )}
      </div>

      {disabled && (
        <div className="border-t border-border px-2.5 py-1.5">
          <Badge variant="danger" title={disabledReason ?? undefined}>
            Disabled
          </Badge>
          {disabledReason && (
            <p className="mt-1 text-[11px] leading-snug text-muted-foreground">
              {humanReason(disabledReason)}
            </p>
          )}
        </div>
      )}

      {manual && (
        <div className="border-t border-border p-2.5">
          <AddTriggerMenu workflowId={workflowId} />
        </div>
      )}

      {editing && trigger && (
        <TriggerDialog
          workflowId={workflowId}
          kind={trigger.kind}
          trigger={trigger}
          open
          onOpenChange={(next) => !next && setEditing(false)}
        />
      )}
      {manual && running && (
        <ManualRunDialog
          workflowId={workflowId}
          published={workflow.active_version_id !== null}
          open
          onOpenChange={(next) => !next && setRunning(false)}
        />
      )}

      <Handle
        type="source"
        position={Position.Right}
        id="main"
        className="!size-2.5 !border-2 !border-card !bg-muted-foreground"
      />
    </div>
  );
}
