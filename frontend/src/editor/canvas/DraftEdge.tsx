/**
 * The `draftEdge` Edge kind: a curve from an output port to a Node, with a "+" on its middle
 * that inserts a Node between the two. The "+" shows on hover and on selection.
 */
import {
  BaseEdge,
  EdgeLabelRenderer,
  type EdgeProps,
  getBezierPath,
} from "@xyflow/react";
import { Plus } from "lucide-react";
import { useState } from "react";
import { cn } from "../../lib/cn";
import { NODE_ERROR_PORT } from "../graph";
import { useCanvasActions } from "./CanvasContext";

export function DraftEdge({
  id,
  source,
  target,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  sourceHandleId,
  selected,
  markerEnd,
  style,
}: EdgeProps) {
  const { readOnly, openPicker } = useCanvasActions();
  const [hovered, setHovered] = useState(false);
  const [path, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });
  const onError = sourceHandleId === NODE_ERROR_PORT;
  return (
    <>
      {/* biome-ignore lint/a11y/noStaticElementInteractions: hover only reveals the "+" */}
      <g
        onMouseEnter={() => setHovered(true)}
        onMouseLeave={() => setHovered(false)}
      >
        <BaseEdge
          id={id}
          path={path}
          markerEnd={markerEnd}
          interactionWidth={24}
          style={{
            ...style,
            ...(onError ? { strokeDasharray: "5 4" } : {}),
          }}
        />
      </g>
      {!readOnly && (
        <EdgeLabelRenderer>
          {/* biome-ignore lint/a11y/noStaticElementInteractions: hover only reveals the "+" */}
          <div
            className="nodrag nopan absolute"
            style={{
              transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
              pointerEvents: "all",
            }}
            onMouseEnter={() => setHovered(true)}
            onMouseLeave={() => setHovered(false)}
          >
            <button
              type="button"
              aria-label={`Insert a step between ${source} and ${target}`}
              className={cn(
                "flex size-5 items-center justify-center rounded-md border border-input bg-card text-muted-foreground shadow-tile transition-opacity hover:border-ring hover:bg-accent hover:text-foreground",
                hovered || selected ? "opacity-100" : "opacity-0",
              )}
              onClick={(event) => {
                event.stopPropagation();
                openPicker({ source: { kind: "edge", edgeId: id } });
              }}
            >
              <Plus className="size-3.5" />
            </button>
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}
