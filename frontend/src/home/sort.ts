import type { WorkflowOverviewItem } from "../api/workflows";

export type SortKey = "name" | "last_run" | "success";
export type SortDirection = "ascending" | "descending";

export interface SortState {
  key: SortKey;
  direction: SortDirection;
}

/**
 * Sorts the loaded rows. Rows with no value (never run, no finished Run in 7 days) go last
 * whichever way the sort runs, so they do not hide the rows that have one.
 */
export function sortRows(
  items: readonly WorkflowOverviewItem[],
  sort: SortState | null,
): WorkflowOverviewItem[] {
  if (sort === null) return [...items];
  const sign = sort.direction === "ascending" ? 1 : -1;
  const sorted = [...items];
  sorted.sort((a, b) => {
    const left = fieldOf(a, sort.key);
    const right = fieldOf(b, sort.key);
    if (left === null && right === null) return 0;
    if (left === null) return 1;
    if (right === null) return -1;
    if (typeof left === "string" && typeof right === "string") {
      return sign * left.localeCompare(right);
    }
    return sign * ((left as number) - (right as number));
  });
  return sorted;
}

function fieldOf(
  item: WorkflowOverviewItem,
  key: SortKey,
): string | number | null {
  if (key === "name") return item.name;
  if (key === "last_run")
    return item.last_run === null ? null : Date.parse(item.last_run.at);
  return item.success_rate_7d;
}

/** Clicking a column: first ascending, then descending, then back to the server's order. */
export function nextSort(
  current: SortState | null,
  key: SortKey,
): SortState | null {
  if (current === null || current.key !== key)
    return { key, direction: "ascending" };
  if (current.direction === "ascending")
    return { key, direction: "descending" };
  return null;
}
