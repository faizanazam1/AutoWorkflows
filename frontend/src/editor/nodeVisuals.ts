/**
 * How each Node type looks: icon, category and colour. A frontend map, so a new Node type on the
 * server needs no backend change to look right: an unknown type gets the generic fallback.
 *
 * Categories are the groups of the node picker (spec "Editor behaviour"): Flow, Data, Network,
 * Communication, Wait. Add an entry to NODE_VISUALS when a Node type is added to the server.
 */
import {
  AlarmClock,
  Box,
  CalendarClock,
  GitBranch,
  Globe,
  Hand,
  Hash,
  Hourglass,
  type LucideIcon,
  Mail,
  MessageSquare,
  MousePointerClick,
  Radar,
  Repeat,
  Send,
  ShieldCheck,
  Shuffle,
  Sparkles,
  Table,
  Webhook,
  Workflow,
} from "lucide-react";

export type NodeCategory =
  | "flow"
  | "data"
  | "network"
  | "communication"
  | "wait"
  | "other";

export interface CategoryStyle {
  label: string;
  /** The category's colour as a CSS colour. Tiles tint their background and border from it. */
  color: string;
  /** The order of the groups in the picker. */
  order: number;
}

export const CATEGORY_STYLES: Record<NodeCategory, CategoryStyle> = {
  flow: { label: "Flow", color: "#9b87f5", order: 0 },
  data: { label: "Data", color: "#4d9cf6", order: 1 },
  network: { label: "Network", color: "#2fbf9b", order: 2 },
  communication: { label: "Communication", color: "#f06fa3", order: 3 },
  wait: { label: "Wait", color: "#f0a53a", order: 4 },
  other: { label: "Other", color: "#8b90a0", order: 5 },
};

export interface NodeVisual {
  icon: LucideIcon;
  category: NodeCategory;
  /** The name shown when a Node has no name of its own and in the picker. */
  label: string;
  /** One line for the picker. */
  description: string;
}

export const NODE_VISUALS: Readonly<Record<string, NodeVisual>> = {
  condition: {
    icon: GitBranch,
    category: "flow",
    label: "Condition",
    description: "Branch on a true or false Expression.",
  },
  loop: {
    icon: Repeat,
    category: "flow",
    label: "Loop",
    description: "Run a Body Workflow once per item.",
  },
  subworkflow: {
    icon: Workflow,
    category: "flow",
    label: "Sub-workflow",
    description: "Run another Workflow and use its output.",
  },
  transform: {
    icon: Shuffle,
    category: "data",
    label: "Transform",
    description: "Reshape data with a JSONata Expression.",
  },
  http: {
    icon: Globe,
    category: "network",
    label: "HTTP",
    description: "Call a URL and read the response.",
  },
  email: {
    icon: Mail,
    category: "communication",
    label: "Email",
    description: "Send an email over SMTP or Resend.",
  },
  ai: {
    icon: Sparkles,
    category: "network",
    label: "AI",
    description: "Ask a model (Claude, OpenAI, Gemini or compatible) a prompt.",
  },
  discord: {
    icon: MessageSquare,
    category: "communication",
    label: "Discord",
    description: "Post a message to a Discord webhook.",
  },
  slack: {
    icon: Hash,
    category: "communication",
    label: "Slack",
    description:
      "Post a message to a Slack channel through an incoming webhook.",
  },
  telegram: {
    icon: Send,
    category: "communication",
    label: "Telegram",
    description: "Send a message through a Telegram bot.",
  },
  google_sheets: {
    icon: Table,
    category: "data",
    label: "Google Sheets",
    description: "Append rows to, or read rows from, a Google Sheet.",
  },
  delay: {
    icon: AlarmClock,
    category: "wait",
    label: "Delay",
    description: "Pause for a fixed time.",
  },
  wait: {
    icon: Hourglass,
    category: "wait",
    label: "Wait",
    description: "Pause until a URL is called.",
  },
  approval: {
    icon: ShieldCheck,
    category: "wait",
    label: "Approval",
    description: "Pause until a person approves or rejects.",
  },
};

/** What an unknown Node type looks like. */
export const FALLBACK_VISUAL: NodeVisual = {
  icon: Box,
  category: "other",
  label: "Node",
  description: "",
};

/** The visuals for a Node type, or the generic fallback labelled with the type itself. */
export function visualFor(type: string): NodeVisual {
  return NODE_VISUALS[type] ?? { ...FALLBACK_VISUAL, label: type };
}

export function categoryStyleFor(type: string): CategoryStyle {
  return CATEGORY_STYLES[visualFor(type).category];
}

/** The kinds of Trigger a Workflow can have. They are cards on the canvas, never Draft Nodes. */
export type TriggerKind = "webhook" | "schedule" | "polling" | "manual";

export interface TriggerVisual {
  icon: LucideIcon;
  label: string;
  color: string;
}

export const TRIGGER_VISUALS: Record<TriggerKind, TriggerVisual> = {
  webhook: { icon: Webhook, label: "Webhook", color: "#ff7a66" },
  schedule: { icon: CalendarClock, label: "Schedule", color: "#ff7a66" },
  polling: { icon: Radar, label: "Polling", color: "#ff7a66" },
  manual: { icon: MousePointerClick, label: "Manual", color: "#ff7a66" },
};

/** The visuals for a Trigger kind. An unknown kind gets a generic hand icon. */
export function triggerVisualFor(kind: string): TriggerVisual {
  return (
    (TRIGGER_VISUALS as Record<string, TriggerVisual | undefined>)[kind] ?? {
      icon: Hand,
      label: kind,
      color: "#ff7a66",
    }
  );
}
