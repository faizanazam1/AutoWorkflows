import { Handle, type NodeProps, Position } from "@xyflow/react";
import { type DraftFlowNode, NODE_INPUT_HANDLE } from "./graph";

/** Spreads the port handles evenly down the right edge, so each one has its own place to attach. */
function portTop(index: number, count: number): string {
  return `${((index + 1) / (count + 1)) * 100}%`;
}

/**
 * One Node on the canvas. It has one input handle and one output handle per port its type
 * declares, plus the error port every Node has. The handle ids are the port names, so an Edge's
 * `port` is its `sourceHandle`.
 */
export function NodeCard({ data, selected }: NodeProps<DraftFlowNode>) {
  const classes = [
    "aw-node",
    selected ? "aw-node--selected" : "",
    data.invalid ? "aw-node--error" : "",
    data.known ? "" : "aw-node--unknown",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={classes} data-node-key={data.key}>
      <Handle
        type="target"
        position={Position.Left}
        id={NODE_INPUT_HANDLE}
        className="aw-handle"
      />
      <div className="aw-node__title">{data.key}</div>
      <div className="aw-node__type">
        {data.type} v{data.typeVersion}
        {data.known ? "" : " (not available)"}
      </div>
      {data.ports.map((port, index) => (
        <div key={port}>
          <span
            className="aw-node__port"
            style={{ top: portTop(index, data.ports.length) }}
          >
            {port}
          </span>
          <Handle
            type="source"
            position={Position.Right}
            id={port}
            className={
              port === "error" ? "aw-handle aw-handle--error" : "aw-handle"
            }
            style={{ top: portTop(index, data.ports.length) }}
          />
        </div>
      ))}
    </div>
  );
}
