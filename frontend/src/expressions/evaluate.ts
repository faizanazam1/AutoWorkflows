/**
 * The editor's one JSONata evaluation wrapper (spec "Expressions and Templates", ADR-0007).
 *
 * It mirrors `src/autoworkflows/infra/expressions.py`: the same guardrail values, the same
 * unsupported features, the same error codes, and the same undefined sentinel. The Python
 * module is the reference for the values. Both sides run the shared corpus in
 * `tests/corpus/expressions.json`, so previews match what the engine does.
 *
 * jsonata-js 2.x takes the stack, timeout and sequence limits as options, so they are native.
 * Its regex engine is the browser RegExp, not RE2, so regex literals are checked for the two
 * constructs RE2 rejects (backreferences and lookaround) before evaluation.
 *
 * Not bounded: the browser main thread cannot be preempted. The timeout is checked between
 * evaluation steps, so one long native call (a huge string operation, say) runs to completion.
 */
import jsonata from "jsonata";

export const UNDEFINED: unique symbol = Symbol("UNDEFINED");

export type ExpressionErrorCode =
  | "expression_syntax"
  | "expression_error"
  | "expression_timeout"
  | "expression_too_deep"
  | "expression_sequence_limit"
  | "unsupported_feature";

export const STACK_DEPTH = 200;
export const TIMEOUT_MS = 200;
export const SEQUENCE_LIMIT = 10_000;
const UNSUPPORTED_CHARACTERS = ["«", "»"];

export class ExpressionError extends Error {
  readonly code: ExpressionErrorCode;

  constructor(code: ExpressionErrorCode, message: string) {
    super(message);
    this.name = "ExpressionError";
    this.code = code;
  }
}

// jsonata-js throws plain objects with a `code`, not Error instances.
const RUNTIME_CODES = new Map<string, ExpressionErrorCode>([
  ["D1011", "expression_too_deep"],
  ["D1012", "expression_timeout"],
  ["D2014", "expression_sequence_limit"],
  ["D2015", "expression_sequence_limit"],
]);

/** Checks syntax and the unsupported features. Throws ExpressionError. */
export function parse(expression: string): void {
  build(expression);
}

/**
 * Evaluates against `input`. Resolves to the JSON value, null for JSON null, or UNDEFINED
 * when the expression yields nothing. Rejects with ExpressionError.
 */
export async function evaluate(
  expression: string,
  input: unknown,
): Promise<unknown> {
  const expr = build(expression);
  let result: unknown;
  try {
    result = await expr.evaluate(input);
  } catch (error) {
    throw classify(error);
  }
  return toJson(result);
}

function build(expression: string): jsonata.Expression {
  for (const character of UNSUPPORTED_CHARACTERS) {
    if (expression.includes(character)) {
      throw new ExpressionError(
        "unsupported_feature",
        `The character ${character} is not supported in expressions`,
      );
    }
  }
  try {
    const expr = jsonata(expression, {
      timeout: TIMEOUT_MS,
      stack: STACK_DEPTH,
      sequence: SEQUENCE_LIMIT,
    });
    checkRegexLiterals(expr.ast(), new Set());
    return expr;
  } catch (error) {
    throw classify(error);
  }
}

/** Returns the RE2-unsupported construct a regex pattern uses, or undefined if none. */
export function unsupportedRegexConstruct(pattern: string): string | undefined {
  let inClass = false;
  for (let i = 0; i < pattern.length; i++) {
    const char = pattern[i];
    if (char === "\\") {
      if (/[1-9]/.test(pattern[i + 1] ?? "")) {
        return "a backreference";
      }
      i++;
    } else if (inClass) {
      if (char === "]") {
        inClass = false;
      }
    } else if (char === "[") {
      inClass = true;
      // A ] directly after [ or [^ is a literal, not the end of the class.
      if (pattern[i + 1] === "^") {
        i++;
      }
      if (pattern[i + 1] === "]") {
        i++;
      }
    } else if (
      char === "(" &&
      /^\(\?(?:=|!|<=|<!)/.test(pattern.slice(i, i + 4))
    ) {
      return "lookaround";
    }
  }
  return undefined;
}

function checkRegexLiterals(node: unknown, seen: Set<object>): void {
  if (typeof node !== "object" || node === null || seen.has(node)) {
    return;
  }
  seen.add(node);
  if (Array.isArray(node)) {
    for (const item of node) {
      checkRegexLiterals(item, seen);
    }
    return;
  }
  const record = node as Record<string, unknown>;
  if (record.type === "regex" && record.value instanceof RegExp) {
    const construct = unsupportedRegexConstruct(record.value.source);
    if (construct !== undefined) {
      throw new ExpressionError(
        "unsupported_feature",
        `The regular expression uses ${construct}, which RE2 does not support`,
      );
    }
  }
  for (const value of Object.values(record)) {
    checkRegexLiterals(value, seen);
  }
}

function classify(error: unknown): ExpressionError {
  if (error instanceof ExpressionError) {
    return error;
  }
  const message = messageOf(error);
  const code = codeOf(error);
  const runtime = code === undefined ? undefined : RUNTIME_CODES.get(code);
  if (runtime !== undefined) {
    return new ExpressionError(runtime, message);
  }
  if (code !== undefined && /^S\d/.test(code)) {
    return new ExpressionError("expression_syntax", message);
  }
  if (error instanceof RangeError && /call stack/i.test(message)) {
    return new ExpressionError(
      "expression_too_deep",
      "The expression recursed too deeply",
    );
  }
  return new ExpressionError("expression_error", message);
}

function messageOf(error: unknown): string {
  if (error instanceof Error) {
    return error.message;
  }
  if (typeof error === "object" && error !== null && "message" in error) {
    return String(error.message);
  }
  return String(error);
}

function codeOf(error: unknown): string | undefined {
  if (typeof error === "object" && error !== null && "code" in error) {
    return typeof error.code === "string" ? error.code : undefined;
  }
  return undefined;
}

function toJson(result: unknown): unknown {
  if (result === undefined) {
    return UNDEFINED;
  }
  return jsonValue(result);
}

/** Converts a result to plain JSON. Undefined inside a container becomes null, as in Python. */
function jsonValue(value: unknown): unknown {
  if (value === null || value === undefined) {
    return null;
  }
  if (typeof value === "string" || typeof value === "boolean") {
    return value;
  }
  if (typeof value === "number" && Number.isFinite(value)) {
    return value;
  }
  if (Array.isArray(value)) {
    return value.map(jsonValue);
  }
  // jsonata builds its result objects with a null prototype.
  if (typeof value === "object" && isPlainObject(value)) {
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [key, jsonValue(item)]),
    );
  }
  throw new ExpressionError(
    "expression_error",
    "The expression produced a value that is not JSON",
  );
}

function isPlainObject(value: object): boolean {
  const prototype = Object.getPrototypeOf(value);
  return prototype === Object.prototype || prototype === null;
}
