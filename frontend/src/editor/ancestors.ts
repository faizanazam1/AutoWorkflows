import type { Draft } from "../api/types";

/**
 * The keys of every Node with a path to `key` along the Draft's Edges, in no particular order.
 * Templates may only reference these (spec story 13, "a Template referencing a non-ancestor" is
 * refused at save), so the editor offers exactly these. The node itself is never included.
 */
export function ancestorKeys(draft: Draft, key: string): string[] {
  const incoming = new Map<string, string[]>();
  for (const edge of draft.edges) {
    const list = incoming.get(edge.to) ?? [];
    list.push(edge.from);
    incoming.set(edge.to, list);
  }
  const seen = new Set<string>();
  const queue = [...(incoming.get(key) ?? [])];
  while (queue.length > 0) {
    const current = queue.shift() as string;
    if (seen.has(current)) continue;
    seen.add(current);
    queue.push(...(incoming.get(current) ?? []));
  }
  seen.delete(key);
  return [...seen];
}
