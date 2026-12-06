/**
 * Renaming a Node key rewrites every reference to it (spec "Draft and Publish", story 20).
 *
 * A Step is referenced in two places:
 *  - Templates: `{{ steps.<key>.… }}` placeholders in string config values. Only the text
 *    inside a placeholder is rewritten; the literal text around it is left alone.
 *  - JSONata: the raw expression fields a Node type declares (its `expression_fields`, such
 *    as a Transform's `/expression`). Their whole value is JSONata.
 *
 * Both use the same JSONata scan. A reference is `steps` followed by `.` and the key, as a
 * root path: not `$steps` (a variable), not `x.steps` (a field of something else), not inside a
 * string literal, and not a longer key (`steps.ab` is not `steps.a`).
 *
 * Everything here is pure. The draft is never mutated.
 */
import type { Draft, DraftNode } from "../api/types";

const KEY_PATTERN = /^[a-z0-9_]{1,40}$/;
const OPEN = "{{";
const CLOSE = "}}";

export class RenameError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "RenameError";
  }
}

/** Mirrors domain/templates.py `_find_close`: the `}}` ending a placeholder that starts at `pos`, or -1. */
function findClose(value: string, pos: number): number {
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

const IDENTIFIER_CHAR = /[A-Za-z0-9_]/;
// Characters that make the `steps` before them something other than the root Step map.
const NOT_A_ROOT_BEFORE = /[A-Za-z0-9_$.`"']/;

/** Rewrites `steps.<oldKey>` roots in one JSONata expression to `steps.<newKey>`. */
export function rewriteJsonataSteps(
  expression: string,
  oldKey: string,
  newKey: string,
): string {
  let out = "";
  let i = 0;
  while (i < expression.length) {
    const char = expression[i] as string;

    if (char === '"' || char === "'") {
      // A string literal: copy it through, honouring backslash escapes.
      const end = endOfStringLiteral(expression, i);
      out += expression.slice(i, end);
      i = end;
      continue;
    }

    if (char === "`") {
      // A backtick-quoted name that is not after `steps.`: a field, copied through.
      const close = expression.indexOf("`", i + 1);
      const end = close === -1 ? expression.length : close + 1;
      out += expression.slice(i, end);
      i = end;
      continue;
    }

    if (char === "s" && isRootSteps(expression, i)) {
      const match = matchStepKey(expression, i, oldKey);
      if (match !== null) {
        out += match.render(newKey);
        i = match.end;
        continue;
      }
    }

    out += char;
    i += 1;
  }
  return out;
}

/** Index just past the string literal that opens at `start`. An unclosed literal runs to the end. */
function endOfStringLiteral(text: string, start: number): number {
  const quote = text[start];
  let i = start + 1;
  while (i < text.length) {
    const char = text[i];
    if (char === "\\") {
      i += 2;
      continue;
    }
    i += 1;
    if (char === quote) return i;
  }
  return text.length;
}

/** True when the `steps` at `index` is a root name: nothing before it that makes it a field or variable. */
function isRootSteps(text: string, index: number): boolean {
  if (!text.startsWith("steps", index)) return false;
  const before = index === 0 ? "" : (text[index - 1] as string);
  if (before !== "" && NOT_A_ROOT_BEFORE.test(before)) return false;
  const after = text[index + "steps".length];
  // `steps` must be a whole name, so `stepsX` is not it.
  return after === undefined || !IDENTIFIER_CHAR.test(after);
}

interface StepKeyMatch {
  end: number;
  render: (newKey: string) => string;
}

/**
 * If `steps<ws>.<ws><oldKey>` starts at `index` and the key is a whole name, returns how to
 * render it with a new key. The key may be bare or backtick-quoted.
 */
function matchStepKey(
  text: string,
  index: number,
  oldKey: string,
): StepKeyMatch | null {
  let i = index + "steps".length;
  const dotPrefix = /^\s*\.\s*/.exec(text.slice(i));
  if (dotPrefix === null) return null;
  const prefix = `steps${dotPrefix[0]}`;
  i += dotPrefix[0].length;

  if (text[i] === "`") {
    const close = text.indexOf("`", i + 1);
    if (close === -1 || text.slice(i + 1, close) !== oldKey) return null;
    return {
      end: close + 1,
      render: (newKey) => `${prefix}\`${newKey}\``,
    };
  }

  if (!text.startsWith(oldKey, i)) return null;
  const after = text[i + oldKey.length];
  if (after !== undefined && IDENTIFIER_CHAR.test(after)) return null;
  return {
    end: i + oldKey.length,
    render: (newKey) => `${prefix}${newKey}`,
  };
}

/**
 * Rewrites the `{{ … }}` placeholders of a Template. A string with no placeholder, or with an
 * unclosed one, comes back unchanged: the server rejects a broken Template on save, and the
 * editor should not guess at it.
 */
export function rewriteTemplate(
  value: string,
  oldKey: string,
  newKey: string,
): string {
  let out = "";
  let cursor = 0;
  for (;;) {
    const start = value.indexOf(OPEN, cursor);
    if (start === -1) break;
    const end = findClose(value, start + OPEN.length);
    // An unclosed placeholder is left as it is, with everything after it.
    if (end === -1) break;
    const expression = value.slice(start + OPEN.length, end);
    out += value.slice(cursor, start + OPEN.length);
    out += rewriteJsonataSteps(expression, oldKey, newKey);
    out += CLOSE;
    cursor = end + CLOSE.length;
  }
  return out + value.slice(cursor);
}

/** Looks up the raw-JSONata fields of a Node type. Unknown types declare none. */
export type ExpressionFieldLookup = (
  type: string,
  typeVersion: number,
) => readonly string[];

function escapePointerPart(part: string): string {
  return part.replace(/~/g, "~0").replace(/\//g, "~1");
}

/**
 * Rewrites one config value. `pointer` is the JSON pointer of the value, relative to the
 * config object, so an expression field is matched exactly.
 */
function rewriteValue(
  value: unknown,
  pointer: string,
  expressionPointers: ReadonlySet<string>,
  oldKey: string,
  newKey: string,
): unknown {
  if (typeof value === "string") {
    if (expressionPointers.has(pointer)) {
      return rewriteJsonataSteps(value, oldKey, newKey);
    }
    return value.includes(OPEN)
      ? rewriteTemplate(value, oldKey, newKey)
      : value;
  }
  if (Array.isArray(value)) {
    return value.map((item, index) =>
      rewriteValue(
        item,
        `${pointer}/${index}`,
        expressionPointers,
        oldKey,
        newKey,
      ),
    );
  }
  if (typeof value === "object" && value !== null) {
    const out: Record<string, unknown> = {};
    for (const [key, child] of Object.entries(value)) {
      out[key] = rewriteValue(
        child,
        `${pointer}/${escapePointerPart(key)}`,
        expressionPointers,
        oldKey,
        newKey,
      );
    }
    return out;
  }
  return value;
}

function rewriteNode(
  node: DraftNode,
  oldKey: string,
  newKey: string,
  expressionFields: ExpressionFieldLookup,
): DraftNode {
  const pointers = new Set(expressionFields(node.type, node.type_version));
  const config = rewriteValue(
    node.config,
    "",
    pointers,
    oldKey,
    newKey,
  ) as Record<string, unknown>;
  return {
    ...node,
    key: node.key === oldKey ? newKey : node.key,
    config,
  };
}

/**
 * Renames a Node key across the draft: the Node's key, every Edge that starts or ends at it,
 * and every reference to `steps.<oldKey>` in the config of every Node.
 *
 * Throws RenameError when the new key does not match [a-z0-9_]{1,40}, when another Node
 * already has it, or when the old key is not in the draft. Renaming a key to itself returns
 * an equal draft.
 */
export function renameNodeKey(
  draft: Draft,
  oldKey: string,
  newKey: string,
  expressionFields: ExpressionFieldLookup,
): Draft {
  if (!draft.nodes.some((node) => node.key === oldKey)) {
    throw new RenameError(`There is no node called ${oldKey}`);
  }
  if (oldKey === newKey) {
    return { ...draft, nodes: [...draft.nodes], edges: [...draft.edges] };
  }
  if (!KEY_PATTERN.test(newKey)) {
    throw new RenameError(
      "A node key uses only lowercase letters, digits and underscores, up to 40 characters",
    );
  }
  if (draft.nodes.some((node) => node.key === newKey)) {
    throw new RenameError(`Another node is already called ${newKey}`);
  }

  return {
    ...draft,
    nodes: draft.nodes.map((node) =>
      rewriteNode(node, oldKey, newKey, expressionFields),
    ),
    edges: draft.edges.map((edge) => ({
      ...edge,
      from: edge.from === oldKey ? newKey : edge.from,
      to: edge.to === oldKey ? newKey : edge.to,
    })),
  };
}
