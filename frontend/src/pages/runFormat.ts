import type { Run } from "../api/types";

/** The time a Run took, or what it is doing if it has not finished yet. */
export function durationText(
  run: Pick<Run, "started_at" | "finished_at">,
): string {
  if (run.started_at === null) return "Not started";
  if (run.finished_at === null) return "In progress";
  const ms = Date.parse(run.finished_at) - Date.parse(run.started_at);
  if (Number.isNaN(ms) || ms < 0) return "—";
  if (ms < 1000) return `${ms} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`;
}

export function timeText(value: string | null): string {
  return value === null ? "—" : new Date(value).toLocaleString();
}

/** A one-line summary of a Step's error, whatever shape the engine stored it in. */
export function errorSummary(error: unknown): string {
  if (error === null || error === undefined) return "";
  if (typeof error === "object") {
    const record = error as Record<string, unknown>;
    if (typeof record.message === "string") return record.message;
    if (typeof record.error_class === "string") return record.error_class;
  }
  return JSON.stringify(error);
}

/** Pretty JSON for input, output and error. The backend has already scrubbed secrets. */
export function prettyJson(value: unknown): string {
  return value === undefined || value === null
    ? ""
    : JSON.stringify(value, null, 2);
}
