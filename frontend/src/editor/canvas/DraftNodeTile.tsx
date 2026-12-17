/**
 * The `draftNode` canvas kind: one Draft Node as a compact icon tile (n8n style). A rounded tile
 * in the colour of the Node's category, the Node's name underneath and its type as a muted
 * subtitle. Output ports are labelled when there is more than one; every port with no Edge has a
 * "+" that opens the picker; the `error` port is a small red handle that shows on hover, on
 * selection and when it has an Edge.
 *
 * It draws every Node status with an icon and a label as well as a colour (never colour alone).
 */
import { Handle, type NodeProps, NodeToolbar, Position } from "@xyflow/react";
import { AlertTriangle, Plus, Repeat, Trash2, Waypoints } from "lucide-react";
import { Link } from "react-router";
import { cn } from "../../lib/cn";
import {
  type DraftFlowNode,
  NODE_ERROR_PORT,
  NODE_INPUT_HANDLE,
} from "../graph";
import { NODE_STATUS_META } from "../nodeStatus";
import { categoryStyleFor, visualFor } from "../nodeVisuals";
import { useCanvasActions } from "./CanvasContext";

const TILE_WIDTH = 64;
const ROW = 28;

/** The centre of each port, measured from the top of the tile. */
export function portLayout(declared: readonly string[]): {
  height: number;
  tops: Record<string, number>;
} {
  const tops: Record<string, number> = {};
  if (declared.length <= 1) {
    const height = 64;
    for (const port of declared) tops[port] = height / 2;
    tops[NODE_ERROR_PORT] = height - 10;
    return { height, tops };
  }
  const height = ROW * (declared.length + 1) + 8;
  declared.forEach((port, index) => {
    tops[port] = 8 + ROW / 2 + index * ROW;
  });
  tops[NODE_ERROR_PORT] = height - 14;
  return { height, tops };
}

function portAriaLabel(key: string, port: string, labelled: boolean): string {
  if (port === NODE_ERROR_PORT) return `Add an error path after ${key}`;
  return labelled
    ? `Add a step after ${key} on ${port}`
    : `Add a step after ${key}`;
}

export function DraftNodeTile({ data, selected }: NodeProps<DraftFlowNode>) {
  const { readOnly, openPicker, deleteNode } = useCanvasActions();
  const visual = visualFor(data.type);
  const color = categoryStyleFor(data.type).color;
  const Icon = visual.icon;
  const status = NODE_STATUS_META[data.status];
  const StatusIcon = status.icon;

  const declared = data.ports.filter((port) => port !== NODE_ERROR_PORT);
  const labelled = declared.length > 1;
  const { height, tops } = portLayout(declared);
  const connected = new Set(data.connectedPorts);
  const errorConnected = connected.has(NODE_ERROR_PORT);

  return (
    <div
      className="group/tile flex w-[120px] flex-col items-center gap-1.5"
      data-node-key={data.key}
      data-status={data.status}
      data-invalid={data.invalid ? "true" : undefined}
      data-known={data.known ? "true" : "false"}
    >
      {!readOnly && (
        <NodeToolbar position={Position.Top} offset={10}>
          <div className="flex items-center gap-0.5 rounded-lg border border-border bg-popover p-0.5 shadow-pop">
            {!errorConnected && (
              <button
                type="button"
                aria-label={`Add an error path after ${data.key}`}
                title="Add error path"
                className="flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-foreground"
                onClick={() =>
                  openPicker({
                    source: {
                      kind: "port",
                      nodeKey: data.key,
                      port: NODE_ERROR_PORT,
                    },
                  })
                }
              >
                <Waypoints className="size-4" />
              </button>
            )}
            <button
              type="button"
              aria-label={`Delete ${data.key}`}
              title="Delete"
              className="flex size-7 items-center justify-center rounded-md text-muted-foreground hover:bg-accent hover:text-danger"
              onClick={() => deleteNode(data.key)}
            >
              <Trash2 className="size-4" />
            </button>
          </div>
        </NodeToolbar>
      )}
      <div
        className={cn(
          "relative flex items-center justify-center rounded-2xl border-[1.5px] bg-card shadow-tile transition-shadow",
          data.known ? "" : "border-dashed",
          selected && "ring-2 ring-ring ring-offset-2 ring-offset-canvas",
          !selected && data.status !== "idle" && status.ring,
          data.invalid && "border-danger",
        )}
        style={{
          width: TILE_WIDTH,
          height,
          borderColor: data.invalid ? undefined : `${color}80`,
          backgroundColor: `color-mix(in oklab, ${color} 16%, var(--card))`,
        }}
      >
        <Handle
          type="target"
          position={Position.Left}
          id={NODE_INPUT_HANDLE}
          className="!size-3 !border-2 !border-card !bg-muted-foreground"
        />
        <Icon className="size-7" style={{ color }} aria-hidden />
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
        {[...declared, NODE_ERROR_PORT].map((port) => {
          const isError = port === NODE_ERROR_PORT;
          const top = tops[port] as number;
          const hasEdge = connected.has(port);
          const show = !isError || hasEdge || selected;
          return (
            <div key={port}>
              <Handle
                type="source"
                position={Position.Right}
                id={port}
                data-port={port}
                className={cn(
                  isError
                    ? "!size-2 !border !border-card !bg-danger transition-opacity"
                    : "!size-3 !border-2 !border-card !bg-muted-foreground",
                  isError && !show && "opacity-0 group-hover/tile:opacity-100",
                )}
                style={{ top }}
              />
              <div
                className={cn(
                  "pointer-events-none absolute left-full flex -translate-y-1/2 items-center",
                  isError &&
                    !show &&
                    "opacity-0 transition-opacity group-hover/tile:opacity-100 group-focus-within/tile:opacity-100",
                )}
                style={{ top }}
              >
                {labelled && !isError && (
                  <span className="absolute bottom-full left-3.5 mb-[3px] text-[10px] leading-none font-medium text-muted-foreground">
                    {port}
                  </span>
                )}
                {isError && (
                  <span className="absolute bottom-full left-3.5 mb-[3px] text-[9px] leading-none text-danger">
                    error
                  </span>
                )}
                {!hasEdge && !readOnly && (
                  <>
                    <span
                      aria-hidden
                      className={cn(
                        "ml-2.5 h-px w-4",
                        isError ? "bg-danger/60" : "bg-foreground/40",
                      )}
                    />
                    <button
                      type="button"
                      aria-label={portAriaLabel(data.key, port, labelled)}
                      className={cn(
                        "nodrag nopan pointer-events-auto flex size-[18px] items-center justify-center rounded-md border bg-card text-muted-foreground shadow-tile transition-colors hover:text-foreground",
                        isError
                          ? "border-danger/60 hover:border-danger hover:bg-danger/10 hover:text-danger"
                          : "border-input hover:border-ring hover:bg-accent",
                      )}
                      onClick={(event) => {
                        event.stopPropagation();
                        openPicker({
                          source: { kind: "port", nodeKey: data.key, port },
                        });
                      }}
                    >
                      <Plus className="size-3" />
                    </button>
                  </>
                )}
              </div>
            </div>
          );
        })}
      </div>
      <div
        className="w-full truncate text-center text-xs font-medium"
        title={data.name ?? data.key}
      >
        {data.name ?? data.key}
      </div>
      <div className="-mt-1 w-full truncate text-center text-[10px] text-muted-foreground">
        {data.known ? visual.label : `${data.type} (not available)`}
      </div>
      {data.childRuns && (
        <Link
          to={data.childRuns.href}
          aria-label={`${data.childRuns.count} child ${data.childRuns.count === 1 ? "run" : "runs"}`}
          className="nodrag nopan -mt-0.5 flex items-center gap-1 rounded-full border border-border bg-card px-1.5 py-0.5 text-[10px] text-muted-foreground hover:text-foreground"
        >
          <Repeat className="size-2.5" aria-hidden />
          {data.childRuns.count} {data.childRuns.count === 1 ? "run" : "runs"}
        </Link>
      )}
    </div>
  );
}
