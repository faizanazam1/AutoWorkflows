/**
 * Runs the shared expression corpus through the reference jsonata library (spec "Testing
 * Decisions", Seam C). The same file runs through the Python Expressions interface in
 * tests/infra/test_expression_corpus.py. A divergence fails one side or the other.
 */
import { describe, expect, it } from "vitest";
import corpusJson from "../../../tests/corpus/expressions.json";
import knownJson from "../../../tests/corpus/known_divergences.json";
import {
  ExpressionError,
  type ExpressionErrorCode,
  evaluate,
  UNDEFINED,
} from "./evaluate";

type Category =
  | "syntax"
  | "type"
  | "too_deep"
  | "timeout"
  | "sequence_limit"
  | "unsupported";

interface CorpusCase {
  name: string;
  expression: string;
  input: unknown;
  expect: { value?: unknown; undefined?: boolean; error?: string };
}

type Outcome =
  | { kind: "value"; value: unknown }
  | { kind: "undefined" }
  | { kind: "error"; category: string };

const corpus: CorpusCase[] = corpusJson;

interface KnownDivergence {
  name: string;
  expression: string;
  input: unknown;
  python: CorpusCase["expect"];
  js: CorpusCase["expect"];
}

const known: KnownDivergence[] = knownJson;

const CATEGORY: Record<ExpressionErrorCode, Category> = {
  expression_syntax: "syntax",
  expression_error: "type",
  expression_too_deep: "too_deep",
  expression_timeout: "timeout",
  expression_sequence_limit: "sequence_limit",
  unsupported_feature: "unsupported",
};

async function outcomeOf(testCase: CorpusCase): Promise<Outcome> {
  try {
    const value = await evaluate(testCase.expression, testCase.input);
    return value === UNDEFINED
      ? { kind: "undefined" }
      : { kind: "value", value };
  } catch (error) {
    if (error instanceof ExpressionError) {
      return { kind: "error", category: CATEGORY[error.code] };
    }
    throw error;
  }
}

function expectedOutcome(expectation: CorpusCase["expect"]): Outcome {
  if (expectation.error !== undefined) {
    return { kind: "error", category: expectation.error };
  }
  if (expectation.undefined === true) {
    return { kind: "undefined" };
  }
  return { kind: "value", value: expectation.value };
}

describe("expression corpus", () => {
  it("has unique case names", () => {
    const names = corpus.map((testCase) => testCase.name);
    expect(new Set(names).size).toBe(names.length);
  });

  it("uses no «…» template strings", () => {
    const offenders = corpus
      .filter((testCase) => /[«»]/.test(testCase.expression))
      .map((testCase) => testCase.name);
    expect(offenders).toEqual([]);
  });

  for (const testCase of corpus) {
    it(testCase.name, async () => {
      expect(await outcomeOf(testCase)).toEqual(
        expectedOutcome(testCase.expect),
      );
    });
  }
});

describe("known divergences (ADR-0007)", () => {
  // Each side's behaviour is pinned, so a change in either library shows up here.
  for (const divergence of known) {
    it(divergence.name, async () => {
      const testCase: CorpusCase = { ...divergence, expect: divergence.js };
      expect(await outcomeOf(testCase)).toEqual(expectedOutcome(divergence.js));
    });
  }
});
