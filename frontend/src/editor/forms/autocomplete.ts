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
  const match = /[A-Za-z0-9_.[\]]*$/.exec(inside);
  const token = match ? match[0] : "";
  return { start: caret - token.length, token };
}

/**
 * The real data of the last Run, for completion that follows its shape. `steps` holds each Node's
 * output by key. `trigger` is the Run's trigger payload when it is known.
 */
export interface TemplateSamples {
  trigger?: unknown;
  steps: Readonly<Record<string, unknown>>;
}

/** One step down a path: a field name, or the first item of a list (JSONata maps over lists). */
function descend(value: unknown, segment: string): unknown {
  const name = segment.replace(/\[\d*\]$/, "");
  let current = value;
  if (Array.isArray(current)) current = current[0];
  if (name !== "") {
    if (typeof current !== "object" || current === null) return undefined;
    current = (current as Record<string, unknown>)[name];
  }
  if (segment.endsWith("]") && Array.isArray(current)) current = current[0];
  return current;
}

/** The field names that follow `token` (up to its last dot) in the real data of the Run. */
function shapeCandidates(token: string, samples: TemplateSamples): string[] {
  const dot = token.lastIndexOf(".");
  if (dot === -1) return [];
  const base = token.slice(0, dot);
  const partial = token.slice(dot + 1);
  const segments = base.split(".");
  let value: unknown;
  let rest: string[];
  if (segments[0] === "trigger") {
    value = samples.trigger;
    rest = segments.slice(1);
  } else if (
    segments[0] === "steps" &&
    segments.length >= 3 &&
    segments[2] === "output"
  ) {
    value = samples.steps[segments[1] as string];
    rest = segments.slice(3);
  } else {
    return [];
  }
  for (const segment of rest) value = descend(value, segment);
  if (Array.isArray(value)) value = value[0];
  if (typeof value !== "object" || value === null) return [];
  return Object.keys(value)
    .filter((name) => name.startsWith(partial))
    .map((name) => `${base}.${name}`)
    .filter((candidate) => candidate !== token);
}

/**
 * The candidates that extend the token: the roots, and once a root is typed with a dot, the fields
 * of the last Run's real data. A candidate typed exactly is not offered again.
 */
export function suggestionsFor(
  ancestors: readonly string[],
  token: string,
  samples?: TemplateSamples,
): string[] {
  const roots = templateRoots(ancestors).filter(
    (candidate) => candidate.startsWith(token) && candidate !== token,
  );
  if (samples === undefined) return roots;
  return [...roots, ...shapeCandidates(token, samples)];
}

/**
 * The sample the Template preview evaluates against: each ancestor's output from the last Run, or
 * null when that Node has not run, and the Run's trigger payload or an empty one.
 */
export function sampleInput(
  ancestors: readonly string[],
  samples?: TemplateSamples,
): {
  trigger: unknown;
  steps: Record<string, { output: unknown }>;
} {
  const steps: Record<string, { output: unknown }> = {};
  for (const key of ancestors) {
    steps[key] = {
      output:
        samples !== undefined && key in samples.steps
          ? samples.steps[key]
          : null,
    };
  }
  return { trigger: samples?.trigger ?? {}, steps };
}
