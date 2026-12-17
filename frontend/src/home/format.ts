import type { WorkflowOverviewItem } from "../api/workflows";
import type { TriggerKind } from "../editor/nodeVisuals";

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

/** "3 min ago", "2 h ago", "5 d ago"; older times show the date. Future times read as "just now". */
export function relativeTime(iso: string, now: number = Date.now()): string {
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return "—";
  const elapsed = now - then;
  if (elapsed < MINUTE) return "just now";
  if (elapsed < HOUR) return `${Math.floor(elapsed / MINUTE)} min ago`;
  if (elapsed < DAY) return `${Math.floor(elapsed / HOUR)} h ago`;
  if (elapsed < 30 * DAY) return `${Math.floor(elapsed / DAY)} d ago`;
  return new Date(then).toLocaleDateString();
}

/** The 7-day success rate as a whole percentage, or a dash when no Run finished in that time. */
export function successRateText(rate: number | null): string {
  return rate === null ? "—" : `${Math.round(rate * 100)}%`;
}

/** The server's Trigger kinds named as the editor's Trigger visuals name them. */
export function triggerKindOf(
  kind: WorkflowOverviewItem["trigger_kinds"][number],
): TriggerKind {
  if (kind === "cron") return "schedule";
  if (kind === "poll") return "polling";
  return kind;
}

/** Whether a Run is still going, so disabling the Workflow now would leave it waiting. */
export function hasRunInFlight(item: WorkflowOverviewItem): boolean {
  return (
    item.last_run !== null &&
    (item.last_run.status === "queued" || item.last_run.status === "running")
  );
}
