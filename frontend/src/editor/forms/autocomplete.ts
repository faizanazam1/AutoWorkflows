/**
 * Autocomplete for Template and Expression fields. The candidates are the Run data a Node can
 * read: `trigger`, and `steps.<key>.output` for each ancestor Node (spec "Expressions and
 * Templates"). The functions are pure so the widgets only wire them to the caret.
 */

/** Every root a Node may reference, in a stable order. */
export function templateRoots(ancestors: readonly string[]): string[] {
  const steps = [...ancestors].sort().map((key) => `steps.${key}.output`);
  return [...steps, "trigger"];
}

export interface ActivePlaceholder {
  /** Where the token starts in the text. */
  start: number;
  /** The characters typed so far in the placeholder, before the caret. */
  token: string;
}

/**
 * The token being typed inside an open `{{ … }}` that ends at the caret, or null when the caret
 * is not inside a placeholder. Plain text is never completed.
 */
export function activePlaceholder(
  text: string,
  caret: number,
): ActivePlaceholder | null {
  const before = text.slice(0, caret);
  const open = before.lastIndexOf("{{");
  if (open === -1) return null;
  if (before.indexOf("}}", open) !== -1) return null;
  const inside = before.slice(open + 2);
  const match = /[A-Za-z0-9_.]*$/.exec(inside);
  const token = match ? match[0] : "";
  return { start: caret - token.length, token };
}

/** The candidates that extend the token. A candidate typed exactly is not offered again. */
export function suggestionsFor(
  ancestors: readonly string[],
  token: string,
): string[] {
  return templateRoots(ancestors).filter(
    (candidate) => candidate.startsWith(token) && candidate !== token,
  );
}

/**
 * The sample the Template preview evaluates against: trigger is empty and each ancestor's output
 * is null, because no Run has produced data yet (spec story 14 wants real test-run outputs later).
 */
export function sampleInput(ancestors: readonly string[]): {
  trigger: Record<string, never>;
  steps: Record<string, { output: null }>;
} {
  const steps: Record<string, { output: null }> = {};
  for (const key of ancestors) steps[key] = { output: null };
  return { trigger: {}, steps };
}
