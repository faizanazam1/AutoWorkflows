/**
 * Template helpers for the editor: placeholder scanning, the live preview, and two static checks
 * (spec "Expressions and Templates").
 *
 * A Template is a string whose `{{ … }}` placeholders are JSONata Expressions. `findClose`
 * mirrors domain/templates.py `_find_close`, so the editor and the engine end a placeholder at
 * the same `}}`. The preview evaluates the placeholders with the JS JSONata library through
 * evaluate.ts. It is a preview: the engine is authoritative (ADR-0007).
 */
import { ExpressionError, evaluate, parse, UNDEFINED } from "./evaluate";

export const OPEN = "{{";
export const CLOSE = "}}";

/** Mirrors domain/templates.py `_find_close`: the `}}` ending a placeholder that starts at `pos`, or -1. */
export function findClose(value: string, pos: number): number {
  let depth = 0;
  let quote: string | null = null;
  let i = pos;
  while (i < value.length) {
    const char = value[i] as string;
    if (quote !== null) {
      if (char === "\\") {
        i += 2;
        continue;
      }
      if (char === quote) quote = null;
    } else if (char === '"' || char === "'" || char === "`") {
      quote = char;
    } else if (char === "(" || char === "[" || char === "{") {
      depth += 1;
    } else if (char === ")" || char === "]" || char === "}") {
      if (char === "}" && depth === 0 && value.startsWith(CLOSE, i)) return i;
      depth = Math.max(0, depth - 1);
    }
    i += 1;
  }
  return -1;
}

export interface Placeholder {
  /** Index of the opening `{{`. */
  start: number;
  /** Index just after the closing `}}`. */
  end: number;
  /** The Expression between the braces, trimmed. */
  source: string;
}

/** Every closed placeholder, in order. An unclosed `{{` is not a placeholder. */
export function placeholdersOf(value: string): Placeholder[] {
  const out: Placeholder[] = [];
  let cursor = 0;
  for (;;) {
    const start = value.indexOf(OPEN, cursor);
    if (start === -1) return out;
    const close = findClose(value, start + OPEN.length);
    if (close === -1) return out;
    out.push({
      start,
      end: close + CLOSE.length,
      source: value.slice(start + OPEN.length, close).trim(),
    });
    cursor = close + CLOSE.length;
  }
}

export type TemplatePart =
  | { kind: "text"; text: string }
  | { kind: "placeholder"; source: string };

/** A Template as alternating literal text and placeholders. */
export function splitTemplate(value: string): TemplatePart[] {
  const parts: TemplatePart[] = [];
  let cursor = 0;
  for (const placeholder of placeholdersOf(value)) {
    if (placeholder.start > cursor) {
      parts.push({
        kind: "text",
        text: value.slice(cursor, placeholder.start),
      });
    }
    parts.push({ kind: "placeholder", source: placeholder.source });
    cursor = placeholder.end;
  }
  if (cursor < value.length) {
    parts.push({ kind: "text", text: value.slice(cursor) });
  }
  return parts;
}

/** The message for a syntax error or unsupported feature in an Expression, or null when it parses. */
export function syntaxProblem(source: string): string | null {
  try {
    parse(source);
    return null;
  } catch (error) {
    if (error instanceof ExpressionError) return error.message;
    throw error;
  }
}

/** The source with the contents of string literals and backtick names blanked out. */
function withoutLiterals(source: string): string {
  let out = "";
  let quote: string | null = null;
  for (let i = 0; i < source.length; i++) {
    const char = source[i] as string;
    if (quote !== null) {
      if (char === "\\") {
        out += "  ";
        i += 1;
        continue;
      }
      if (char === quote) {
        quote = null;
        out += char;
      } else {
        out += " ";
      }
    } else if (char === '"' || char === "'" || char === "`") {
      quote = char;
      out += char;
    } else {
      out += char;
    }
  }
  return out;
}

const REFERENCE = /(^|[^\w$.])(steps|trigger)\./;
const GUARD = /\?:|\?\?/;

/**
 * A static check, not a parse. JSONata's `&` turns null into the text "null", so `"a" & null`
 * gives `"anull"`. A concatenation that reads Run data (`steps.` or `trigger.`) can meet a
 * null, so it is warned about, unless the expression already defaults with `?:` or `??`.
 * Returns the warning, or null.
 */
export function ampersandWarning(source: string): string | null {
  const code = withoutLiterals(source);
  if (!code.includes("&")) return null;
  if (!REFERENCE.test(code)) return null;
  if (GUARD.test(code)) return null;
  return 'A value that may be null is joined with & and would read "null" text. Default it with ?: first.';
}

export interface PlaceholderResult {
  /** Index of the placeholder's opening `{{` in the template. */
  start: number;
  source: string;
  /** The result as the preview shows it: JSON, or "undefined" for a missing path. */
  display: string;
  value: unknown;
  /** Set when the placeholder fails: an expression error code, or "template_undefined". */
  problem?: string;
}

export interface TemplatePreview {
  placeholders: PlaceholderResult[];
  /** The problems the render hit, one per failing placeholder. */
  problems: string[];
  /** The rendered text, or null when any placeholder fails. */
  text: string | null;
  /** When the whole field is one placeholder, its JSON value (which keeps the type). */
  single?: unknown;
}

function displayOf(value: unknown): string {
  return value === UNDEFINED ? "undefined" : JSON.stringify(value);
}

/** Interpolation as the engine does it: a string as is, null as empty, anything else as compact JSON. */
function interpolate(value: unknown): string {
  if (typeof value === "string") return value;
  if (value === null) return "";
  return JSON.stringify(value);
}

/** Evaluates every placeholder of `template` against `input` and renders the text. */
export async function renderTemplate(
  template: string,
  input: unknown,
): Promise<TemplatePreview> {
  const parts = splitTemplate(template);
  const placeholders: PlaceholderResult[] = [];
  const values = new Map<number, unknown>();
  const problems: string[] = [];

  for (const [current, found] of placeholdersOf(template).entries()) {
    try {
      const value = await evaluate(found.source, input);
      values.set(current, value);
      if (value === UNDEFINED) problems.push("template_undefined");
      placeholders.push({
        start: found.start,
        source: found.source,
        display: displayOf(value),
        value,
        ...(value === UNDEFINED ? { problem: "template_undefined" } : {}),
      });
    } catch (error) {
      const code =
        error instanceof ExpressionError ? error.code : "expression_error";
      problems.push(code);
      placeholders.push({
        start: found.start,
        source: found.source,
        display: `error: ${code}`,
        value: UNDEFINED,
        problem: code,
      });
    }
  }

  const single =
    parts.length === 1 && parts[0]?.kind === "placeholder"
      ? placeholders[0]
      : undefined;
  const result: TemplatePreview = {
    placeholders,
    problems,
    text: null,
  };
  if (single !== undefined && single.problem === undefined) {
    result.single = single.value;
  }
  if (problems.length > 0) return result;

  let text = "";
  let index = 0;
  for (const part of parts) {
    if (part.kind === "text") {
      text += part.text;
    } else {
      text += interpolate(values.get(index));
      index += 1;
    }
  }
  result.text = text;
  return result;
}
