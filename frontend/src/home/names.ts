/** Longest Workflow name the server accepts (api/routes/workflows.py `Name`). */
export const NAME_MAX = 100;

const COPY_SUFFIX = " copy";

/**
 * `base` when no Workflow has that name yet, else `base 2`, `base 3`, ... (the first free number).
 */
export function pickFreeName(base: string, taken: readonly string[]): string {
  const names = new Set(taken);
  if (!names.has(base)) return base;
  let number = 2;
  while (names.has(`${base} ${number}`)) number += 1;
  return `${base} ${number}`;
}

/** "<name> copy". The original name is shortened when the copy would pass the name limit. */
export function copyName(name: string): string {
  const room = NAME_MAX - COPY_SUFFIX.length;
  return `${name.slice(0, room)}${COPY_SUFFIX}`;
}

/** A file name for an export: the Workflow's name with characters file systems reject removed. */
export function exportFileName(name: string): string {
  // Control characters and path separators are not allowed in a file name.
  // biome-ignore lint/suspicious/noControlCharactersInRegex: the point is to strip them.
  const cleaned = name.replace(/[\\/:*?"<>|\x00-\x1f]+/g, " ");
  const collapsed = cleaned.replace(/\s+/g, " ").trim();
  return `${collapsed || "workflow"}.json`;
}
