import { Plus } from "lucide-react";
import { useState } from "react";
import type { TriggerKind } from "../../api/triggers";
import { Button } from "../../components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "../../components/ui/popover";
import { triggerVisualFor } from "../nodeVisuals";
import { TriggerDialog } from "./TriggerEditors";

const CHOICES: {
  kind: TriggerKind;
  visual: string;
  label: string;
  hint: string;
}[] = [
  {
    kind: "webhook",
    visual: "webhook",
    label: "Webhook",
    hint: "Called by another service",
  },
  {
    kind: "cron",
    visual: "schedule",
    label: "Schedule",
    hint: "On a cron schedule",
  },
  {
    kind: "poll",
    visual: "polling",
    label: "Polling",
    hint: "Checks a URL for new items",
  },
];

/** "Add trigger": offers webhook, schedule and polling, then opens the editor for the choice. */
export function AddTriggerMenu({ workflowId }: { workflowId: string }) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [kind, setKind] = useState<TriggerKind | null>(null);

  return (
    <>
      <Popover open={menuOpen} onOpenChange={setMenuOpen}>
        <PopoverTrigger asChild>
          <Button
            variant="outline"
            size="sm"
            className="nodrag nopan w-full border-dashed"
          >
            <Plus /> Add trigger
          </Button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-64 p-1.5">
          <ul aria-label="Trigger kinds" className="grid gap-0.5">
            {CHOICES.map((choice) => {
              const visual = triggerVisualFor(choice.visual);
              const Icon = visual.icon;
              return (
                <li key={choice.kind}>
                  <button
                    type="button"
                    className="flex w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-left hover:bg-accent"
                    onClick={() => {
                      setMenuOpen(false);
                      setKind(choice.kind);
                    }}
                  >
                    <span
                      className="flex size-7 shrink-0 items-center justify-center rounded-md"
                      style={{
                        color: visual.color,
                        backgroundColor: `color-mix(in oklab, ${visual.color} 16%, transparent)`,
                      }}
                    >
                      <Icon className="size-3.5" aria-hidden />
                    </span>
                    <span>
                      <span className="block text-sm font-medium">
                        {choice.label}
                      </span>
                      <span className="block text-xs text-muted-foreground">
                        {choice.hint}
                      </span>
                    </span>
                  </button>
                </li>
              );
            })}
          </ul>
        </PopoverContent>
      </Popover>
      {kind !== null && (
        <TriggerDialog
          workflowId={workflowId}
          kind={kind}
          open
          onOpenChange={(open) => !open && setKind(null)}
        />
      )}
    </>
  );
}
