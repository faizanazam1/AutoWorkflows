/**
 * The status a Node tile can show (ticket 06 sets it during Run playback, ticket 04 draws it).
 *
 * `idle` is the editing state: no Run is shown, or the Node has not been reached. The other five
 * match what a Step can be while a Run plays. A tile must show every status with something that
 * is not colour alone: this module gives each one a label and an icon next to its tone.
 */
import {
  CheckCircle2,
  CircleDashed,
  Hourglass,
  Loader2,
  type LucideIcon,
  MinusCircle,
  XCircle,
} from "lucide-react";

export const NODE_STATUSES = [
  "idle",
  "running",
  "succeeded",
  "failed",
  "skipped",
  "waiting",
] as const;

export type NodeStatus = (typeof NODE_STATUSES)[number];

export interface NodeStatusMeta {
  /** Plain words for screen readers and tooltips. */
  label: string;
  icon: LucideIcon;
  /** Tailwind classes for the text and icon colour, and for a soft badge background. */
  text: string;
  badge: string;
  /** Tailwind classes for a ring or border around the tile. */
  ring: string;
  /** True when the icon should spin. */
  spin: boolean;
}

export const NODE_STATUS_META: Record<NodeStatus, NodeStatusMeta> = {
  idle: {
    label: "Not run",
    icon: CircleDashed,
    text: "text-muted-foreground",
    badge: "bg-muted text-muted-foreground",
    ring: "",
    spin: false,
  },
  running: {
    label: "Running",
    icon: Loader2,
    text: "text-info",
    badge: "bg-info/15 text-info",
    ring: "ring-2 ring-info/60",
    spin: true,
  },
  succeeded: {
    label: "Succeeded",
    icon: CheckCircle2,
    text: "text-success",
    badge: "bg-success/15 text-success",
    ring: "ring-2 ring-success/50",
    spin: false,
  },
  failed: {
    label: "Failed",
    icon: XCircle,
    text: "text-danger",
    badge: "bg-danger/15 text-danger",
    ring: "ring-2 ring-danger/60",
    spin: false,
  },
  skipped: {
    label: "Skipped",
    icon: MinusCircle,
    text: "text-muted-foreground",
    badge: "bg-muted text-muted-foreground",
    ring: "opacity-60",
    spin: false,
  },
  waiting: {
    label: "Waiting",
    icon: Hourglass,
    text: "text-warning",
    badge: "bg-warning/15 text-warning",
    ring: "ring-2 ring-warning/50",
    spin: false,
  },
};

/**
 * Maps a Step's server status (pending, queued, running, waiting, succeeded, failed, skipped,
 * upstream_failed, cancelled) to a tile status. A Step that never ran (skipped, upstream failed,
 * cancelled) reads as skipped; one that is not started yet reads as idle.
 */
export function nodeStatusFromStep(status: string): NodeStatus {
  switch (status) {
    case "running":
      return "running";
    case "succeeded":
      return "succeeded";
    case "failed":
      return "failed";
    case "skipped":
    case "upstream_failed":
    case "cancelled":
      return "skipped";
    case "waiting":
      return "waiting";
    default:
      return "idle";
  }
}
