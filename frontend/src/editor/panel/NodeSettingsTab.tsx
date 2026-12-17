import { Repeat, Timer, Waypoints } from "lucide-react";
import { useState } from "react";
import type { DraftNode } from "../../api/types";
import { Button } from "../../components/ui/button";
import { Input, Label } from "../../components/ui/input";
import { Switch } from "../../components/ui/switch";
import { DEFAULT_RETRY, type NodeSettingsPatch } from "./nodeSettings";

function Section({
  icon: Icon,
  title,
  description,
  children,
}: {
  icon: typeof Repeat;
  title: string;
  description: string;
  children?: React.ReactNode;
}) {
  return (
    <section className="grid gap-3 rounded-lg border border-border bg-card p-4">
      <div className="flex items-start gap-3">
        <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-md bg-muted text-muted-foreground">
          <Icon className="size-4" />
        </span>
        <div>
          <h4 className="text-sm font-semibold">{title}</h4>
          <p className="text-xs text-muted-foreground">{description}</p>
        </div>
      </div>
      {children}
    </section>
  );
}

function NumberField({
  id,
  label,
  value,
  min,
  max,
  step,
  allowEmpty = false,
  onChange,
}: {
  id: string;
  label: string;
  value: number;
  min: number;
  max?: number;
  step?: number;
  /** An emptied field is reported as NaN. Otherwise it is ignored, so a half-typed value never saves. */
  allowEmpty?: boolean;
  onChange: (value: number) => void;
}) {
  // What the user is typing, kept apart from the stored value so a half-typed number is not lost.
  const [typed, setTyped] = useState<string | null>(null);
  const shown = typed ?? (Number.isNaN(value) ? "" : String(value));
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Input
        id={id}
        type="number"
        min={min}
        max={max}
        step={step}
        value={shown}
        onChange={(event) => {
          setTyped(event.target.value);
          const next = event.target.valueAsNumber;
          if (allowEmpty || !Number.isNaN(next)) onChange(next);
        }}
        onBlur={() => setTyped(null)}
      />
    </div>
  );
}

/** Retries, timeout and the failure-path shortcut of one Node. */
export function NodeSettingsTab({
  node,
  hasErrorPath,
  canAddErrorPath,
  onChange,
  onAddErrorPath,
}: {
  node: DraftNode;
  hasErrorPath: boolean;
  canAddErrorPath: boolean;
  onChange: (patch: NodeSettingsPatch) => void;
  onAddErrorPath: () => void;
}) {
  const retry = node.retry ?? null;
  return (
    <div className="grid gap-4">
      <Section
        icon={Repeat}
        title="Retry on failure"
        description="Try the node again when it fails with an error that may pass, waiting longer each time."
      >
        <div className="flex items-center justify-between">
          <Label htmlFor="retry-enabled" className="text-sm text-foreground">
            Retry this node
          </Label>
          <Switch
            id="retry-enabled"
            checked={retry !== null}
            onCheckedChange={(on) =>
              onChange({ retry: on ? { ...DEFAULT_RETRY } : null })
            }
          />
        </div>
        {retry !== null && (
          <div className="grid grid-cols-3 gap-3">
            <NumberField
              id="retry-attempts"
              label="Max attempts"
              value={retry.max_attempts}
              min={1}
              max={10}
              onChange={(value) =>
                onChange({
                  retry: { ...retry, max_attempts: Math.round(value) },
                })
              }
            />
            <NumberField
              id="retry-base"
              label="First delay (s)"
              value={retry.base_delay_s}
              min={0.1}
              step={0.5}
              onChange={(value) =>
                onChange({ retry: { ...retry, base_delay_s: value } })
              }
            />
            <NumberField
              id="retry-max"
              label="Longest delay (s)"
              value={retry.max_delay_s}
              min={0.1}
              step={1}
              onChange={(value) =>
                onChange({ retry: { ...retry, max_delay_s: value } })
              }
            />
          </div>
        )}
      </Section>

      <Section
        icon={Timer}
        title="Timeout"
        description="Stop an attempt that takes longer than this. Empty uses the node's own limit."
      >
        <div className="max-w-40">
          <NumberField
            id="timeout"
            label="Seconds (1 to 300)"
            value={node.timeout_s ?? Number.NaN}
            min={1}
            max={300}
            allowEmpty
            onChange={(value) =>
              onChange({
                timeout_s: Number.isNaN(value) ? null : Math.round(value),
              })
            }
          />
        </div>
      </Section>

      <Section
        icon={Waypoints}
        title="On error"
        description={
          hasErrorPath
            ? "A failure path is connected to this node's error port, so a failure here continues along it."
            : "By default a failure here stops the branch. Add a failure path to carry on from the error port."
        }
      >
        <Button
          variant="outline"
          size="sm"
          className="justify-self-start"
          onClick={onAddErrorPath}
          disabled={hasErrorPath || !canAddErrorPath}
        >
          <Waypoints /> Continue on error
        </Button>
      </Section>
    </div>
  );
}
