/**
 * The landing page's picture of a workflow: a small, static copy of the editor's canvas, drawn with
 * the same tiles, colours and run badges, playing back one finished Run. It is decoration, so the
 * whole thing is hidden from screen readers; the page's text says the same in words.
 */
import {
  Check,
  GitBranch,
  Globe,
  Hash,
  type LucideIcon,
  Mail,
  RotateCw,
  Sparkles,
  Webhook,
} from "lucide-react";
import type { CSSProperties } from "react";
import { CATEGORY_STYLES } from "../editor/nodeVisuals";
import { cn } from "../lib/cn";
import "./landing.css";

const WIDTH = 640;
const HEIGHT = 290;
const TILE = 60;

interface DemoNode {
  id: string;
  x: number;
  y: number;
  icon: LucideIcon;
  color: string;
  name: string;
  kind: string;
  /** Seconds into the playback when the node's badge appears. */
  at: number;
  state: "done" | "skipped";
  retried?: boolean;
}

const NODES: DemoNode[] = [
  {
    id: "trigger",
    x: 56,
    y: 140,
    icon: Webhook,
    color: "#ff7a66",
    name: "New order",
    kind: "Webhook",
    at: 0.3,
    state: "done",
  },
  {
    id: "fetch",
    x: 180,
    y: 140,
    icon: Globe,
    color: CATEGORY_STYLES.network.color,
    name: "Fetch customer",
    kind: "HTTP",
    at: 0.9,
    state: "done",
    retried: true,
  },
  {
    id: "check",
    x: 304,
    y: 140,
    icon: GitBranch,
    color: CATEGORY_STYLES.flow.color,
    name: "Total ≥ 100?",
    kind: "Condition",
    at: 1.5,
    state: "done",
  },
  {
    id: "ai",
    x: 440,
    y: 62,
    icon: Sparkles,
    color: CATEGORY_STYLES.network.color,
    name: "Write a thank-you",
    kind: "AI",
    at: 2.1,
    state: "done",
  },
  {
    id: "slack",
    x: 576,
    y: 62,
    icon: Hash,
    color: CATEGORY_STYLES.communication.color,
    name: "Tell #sales",
    kind: "Slack",
    at: 2.7,
    state: "done",
  },
  {
    id: "email",
    x: 440,
    y: 220,
    icon: Mail,
    color: CATEGORY_STYLES.communication.color,
    name: "Send receipt",
    kind: "Email",
    at: 2.1,
    state: "skipped",
  },
];

const EDGES: { from: string; to: string; label?: string; muted?: boolean }[] = [
  { from: "trigger", to: "fetch" },
  { from: "fetch", to: "check" },
  { from: "check", to: "ai", label: "true" },
  { from: "ai", to: "slack" },
  { from: "check", to: "email", label: "false", muted: true },
];

function node(id: string): DemoNode {
  const found = NODES.find((n) => n.id === id);
  if (!found) throw new Error(`No demo node ${id}`);
  return found;
}

function edgePath(fromId: string, toId: string): string {
  const a = node(fromId);
  const b = node(toId);
  const x1 = a.x + TILE / 2;
  const x2 = b.x - TILE / 2;
  const mid = (x1 + x2) / 2;
  return `M ${x1} ${a.y} C ${mid} ${a.y}, ${mid} ${b.y}, ${x2} ${b.y}`;
}

const pct = (value: number, of: number) => `${(value / of) * 100}%`;

export function HeroCanvas({ className }: { className?: string }) {
  return (
    <div
      aria-hidden
      className={cn(
        "relative overflow-hidden rounded-xl border border-border bg-canvas shadow-pop",
        className,
      )}
    >
      {/* Window bar, like the editor's top bar. */}
      <div className="flex h-10 items-center gap-3 border-b border-border bg-card px-4">
        <div className="flex gap-1.5">
          <span className="size-2.5 rounded-full bg-muted-foreground/30" />
          <span className="size-2.5 rounded-full bg-muted-foreground/30" />
          <span className="size-2.5 rounded-full bg-muted-foreground/30" />
        </div>
        <span className="text-xs font-medium">Big order alert</span>
        <span className="rounded-full border border-success/40 bg-success/10 px-2 py-0.5 text-[10px] font-medium text-success">
          Published
        </span>
        <span className="ml-auto flex items-center gap-1.5 text-[11px] text-muted-foreground">
          <span className="landing-fade relative flex size-2" style={delay(3)}>
            <span className="absolute inline-flex size-full rounded-full bg-success" />
          </span>
          <span className="landing-fade" style={delay(3)}>
            Run #128 succeeded in 2.4s
          </span>
        </span>
      </div>

      {/* The canvas: a dot grid, the edges, then the tiles on top. */}
      <div
        className="relative mx-auto"
        style={{
          aspectRatio: `${WIDTH} / ${HEIGHT}`,
          backgroundImage:
            "radial-gradient(circle, color-mix(in oklab, var(--muted-foreground) 22%, transparent) 1px, transparent 1px)",
          backgroundSize: "18px 18px",
        }}
      >
        <svg
          className="absolute inset-0 size-full"
          viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
          preserveAspectRatio="xMidYMid meet"
        >
          <title>Workflow preview</title>
          {EDGES.map((edge) => (
            <g key={`${edge.from}-${edge.to}`}>
              <path
                d={edgePath(edge.from, edge.to)}
                fill="none"
                stroke="var(--input)"
                strokeWidth={1.75}
                strokeDasharray={edge.muted ? "4 4" : undefined}
              />
              {!edge.muted && (
                <path
                  className="landing-draw"
                  d={edgePath(edge.from, edge.to)}
                  fill="none"
                  stroke="var(--brand)"
                  strokeWidth={1.75}
                  pathLength={1}
                  style={delay(node(edge.from).at + 0.25)}
                />
              )}
            </g>
          ))}
          {EDGES.filter((e) => e.label).map((edge) => {
            const to = node(edge.to);
            return (
              <text
                key={edge.label}
                x={to.x - TILE / 2 - 6}
                y={to.y - 6}
                textAnchor="end"
                fontSize={10}
                fontWeight={500}
                fill="var(--muted-foreground)"
              >
                {edge.label}
              </text>
            );
          })}
        </svg>

        {NODES.map((n) => (
          <Tile key={n.id} node={n} />
        ))}
      </div>
    </div>
  );
}

function delay(seconds: number): CSSProperties {
  return { animationDelay: `${seconds}s` };
}

function Tile({ node: n }: { node: DemoNode }) {
  const Icon = n.icon;
  return (
    <div
      className={cn(
        "absolute flex -translate-x-1/2 -translate-y-1/2 flex-col items-center",
        n.state === "skipped" && "opacity-45",
      )}
      style={{
        left: pct(n.x, WIDTH),
        top: pct(n.y, HEIGHT),
        width: pct(120, WIDTH),
      }}
    >
      <div
        className="relative flex aspect-square items-center justify-center rounded-[22%] border-[1.5px] shadow-tile"
        style={{
          width: pct(TILE, 120),
          borderColor: `${n.color}80`,
          backgroundColor: `color-mix(in oklab, ${n.color} 16%, var(--card))`,
        }}
      >
        <Icon className="size-[45%]" style={{ color: n.color }} />
        {n.state === "done" && (
          <span
            className="landing-pop absolute -top-1.5 -right-1.5 flex size-[30%] items-center justify-center rounded-full border border-card bg-success text-background"
            style={delay(n.at)}
          >
            <Check className="size-[70%]" strokeWidth={3} />
          </span>
        )}
      </div>
      <div className="mt-1.5 w-full truncate text-center text-[11px] leading-tight font-medium">
        {n.name}
      </div>
      <div className="w-full truncate text-center text-[10px] leading-tight text-muted-foreground">
        {n.state === "skipped" ? `${n.kind} · skipped` : n.kind}
      </div>
      {n.retried && (
        <div
          className="landing-pop mt-1 flex items-center gap-1 rounded-full border border-warning/40 bg-card px-1.5 py-px text-[9px] font-medium text-warning"
          style={delay(n.at - 0.2)}
        >
          <RotateCw className="size-2.5" />
          2nd try
        </div>
      )}
    </div>
  );
}
