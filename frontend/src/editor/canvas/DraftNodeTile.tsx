/**
 * The `draftNode` canvas kind: one Draft Node as a compact tile. PLACEHOLDER for ticket 04, which
 * replaces this file's body (keep the export name `DraftNodeTile` and the data type in graph.ts).
 *
 * It already draws every Node status with an icon as well as a colour, so playback (ticket 06)
 * works end to end through the skeleton.
 */
import { Handle, type NodeProps, Position } from "@xyflow/react";
import { AlertTriangle } from "lucide-react";
import { cn } from "../../lib/cn";
import { type DraftFlowNode, NODE_INPUT_HANDLE } from "../graph";
import { NODE_STATUS_META } from "../nodeStatus";
import { categoryStyleFor, visualFor } from "../nodeVisuals";

const TILE = 56;

/** Spreads the port handles evenly down the right edge of the tile. */
function portTop(index: number, count: number): number {
  return ((index + 1) / (count + 1)) * TILE;
}

export function DraftNodeTile({ data, selected }: NodeProps<DraftFlowNode>) {
  const visual = visualFor(data.type);
  const color = categoryStyleFor(data.type).color;
  const Icon = visual.icon;
  const status = NODE_STATUS_META[data.status];
  const StatusIcon = status.icon;

  return (
    <div
      className="flex w-[120px] flex-col items-center gap-1.5"
      data-node-key={data.key}
      data-status={data.status}
      data-invalid={data.invalid ? "true" : undefined}
      data-known={data.known ? "true" : "false"}
    >
      <div
        className={cn(
          "relative flex items-center justify-center rounded-xl border bg-card shadow-tile transition-shadow",
          data.known ? "" : "border-dashed",
          selected && "ring-2 ring-ring ring-offset-2 ring-offset-canvas",
          !selected && data.status !== "idle" && status.ring,
          data.invalid && "border-danger",
        )}
        style={{
          width: TILE,
          height: TILE,
          borderColor: data.invalid ? undefined : `${color}66`,
          backgroundColor: `color-mix(in oklab, ${color} 14%, var(--card))`,
        }}
      >
        <Handle
          type="target"
          position={Position.Left}
          id={NODE_INPUT_HANDLE}
          className="!size-2.5 !border-2 !border-card !bg-muted-foreground"
        />
        <Icon className="size-6" style={{ color }} aria-hidden />
        {data.status !== "idle" && (
          <span
            role="img"
            aria-label={status.label}
            className={cn(
              "absolute -top-2 -right-2 flex size-5 items-center justify-center rounded-full border border-card",
              status.badge,
            )}
          >
            <StatusIcon
              className={cn("size-3.5", status.spin && "animate-spin-slow")}
            />
          </span>
        )}
        {data.invalid && (
          <span
            role="img"
            aria-label="Has a problem"
            className="absolute -bottom-2 -left-2 flex size-5 items-center justify-center rounded-full border border-card bg-danger/15 text-danger"
          >
            <AlertTriangle className="size-3.5" />
          </span>
        )}
        {data.ports.map((port, index) => (
          <div key={port}>
            <Handle
              type="source"
              position={Position.Right}
              id={port}
              className={cn(
                "!size-2.5 !border-2 !border-card",
                port === "error" ? "!bg-danger" : "!bg-muted-foreground",
              )}
              style={{ top: portTop(index, data.ports.length) }}
            />
            {data.ports.length > 2 && (
              <span
                className="pointer-events-none absolute left-full ml-2 -translate-y-1/2 text-[10px] leading-none text-muted-foreground"
                style={{ top: portTop(index, data.ports.length) }}
              >
                {port}
              </span>
            )}
          </div>
        ))}
      </div>
      <div className="w-full truncate text-center text-xs font-medium">
        {data.key}
      </div>
      <div className="-mt-1 w-full truncate text-center text-[10px] text-muted-foreground">
        {data.known ? visual.label : `${data.type} (not available)`}
      </div>
    </div>
  );
}
