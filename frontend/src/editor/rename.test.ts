import { describe, expect, it } from "vitest";
import type { Draft, DraftNode } from "../api/types";
import {
  RenameError,
  renameNodeKey,
  rewriteJsonataSteps,
  rewriteTemplate,
} from "./rename";

describe("rewriteJsonataSteps", () => {
  it("rewrites a Step reference at the start of an expression", () => {
    expect(rewriteJsonataSteps("steps.a.output.x", "a", "b")).toBe(
      "steps.b.output.x",
    );
  });

  it("rewrites every reference in one expression", () => {
    expect(rewriteJsonataSteps("steps.a.n + steps.a.m", "a", "fetch")).toBe(
      "steps.fetch.n + steps.fetch.m",
    );
  });

  it("does not rewrite a longer key that starts with the old key", () => {
    expect(rewriteJsonataSteps("steps.ab.output", "a", "b")).toBe(
      "steps.ab.output",
    );
  });

  it("does not rewrite a key that merely ends with the old key", () => {
    expect(rewriteJsonataSteps("steps.xa.output", "a", "b")).toBe(
      "steps.xa.output",
    );
  });

  it("does not rewrite a key continued by underscore or digits", () => {
    expect(rewriteJsonataSteps("steps.a_b + steps.a1", "a", "b")).toBe(
      "steps.a_b + steps.a1",
    );
  });

  it("rewrites the old key when it is followed by a bracket or a minus", () => {
    expect(rewriteJsonataSteps("steps.a[0] - steps.a", "a", "b")).toBe(
      "steps.b[0] - steps.b",
    );
  });

  it("does not rewrite a variable named $steps", () => {
    expect(rewriteJsonataSteps("$steps.a", "a", "b")).toBe("$steps.a");
  });

  it("does not rewrite a path that ends in a steps field", () => {
    expect(rewriteJsonataSteps("trigger.steps.a", "a", "b")).toBe(
      "trigger.steps.a",
    );
  });

  it("does not rewrite text inside string literals", () => {
    expect(
      rewriteJsonataSteps(`"steps.a" & 'steps.a' & steps.a.x`, "a", "b"),
    ).toBe(`"steps.a" & 'steps.a' & steps.b.x`);
  });

  it("keeps escaped quotes inside string literals", () => {
    expect(rewriteJsonataSteps(`"it\\"s steps.a" & steps.a`, "a", "b")).toBe(
      `"it\\"s steps.a" & steps.b`,
    );
  });

  it("rewrites a backtick-quoted key and keeps the quotes", () => {
    expect(rewriteJsonataSteps("steps.`a`.output", "a", "b")).toBe(
      "steps.`b`.output",
    );
  });

  it("tolerates whitespace around the dots", () => {
    expect(rewriteJsonataSteps("steps . a . output", "a", "b")).toBe(
      "steps . b . output",
    );
  });

  it("leaves an expression with no references unchanged", () => {
    expect(rewriteJsonataSteps("$sum(trigger.items.price)", "a", "b")).toBe(
      "$sum(trigger.items.price)",
    );
  });
});

describe("rewriteTemplate", () => {
  it("rewrites the placeholder and keeps the literal text", () => {
    expect(rewriteTemplate("Hello {{ steps.a.output.name }}!", "a", "b")).toBe(
      "Hello {{ steps.b.output.name }}!",
    );
  });

  it("rewrites every placeholder in one string", () => {
    expect(rewriteTemplate("{{ steps.a.x }} and {{steps.a.y}}", "a", "b")).toBe(
      "{{ steps.b.x }} and {{steps.b.y}}",
    );
  });

  it("does not rewrite the same text outside a placeholder", () => {
    expect(rewriteTemplate("see steps.a in the docs", "a", "b")).toBe(
      "see steps.a in the docs",
    );
  });

  it("does not rewrite a longer key inside a placeholder", () => {
    expect(rewriteTemplate("{{ steps.ab.x }}", "a", "b")).toBe(
      "{{ steps.ab.x }}",
    );
  });

  it("finds the closing braces past nested brackets and string literals", () => {
    expect(
      rewriteTemplate(`{{ {"k": "}}", "v": steps.a.x} }} tail`, "a", "b"),
    ).toBe(`{{ {"k": "}}", "v": steps.b.x} }} tail`);
  });

  it("leaves a string with an unclosed placeholder unchanged", () => {
    expect(rewriteTemplate("{{ steps.a.x", "a", "b")).toBe("{{ steps.a.x");
  });
});

function node(
  key: string,
  config: Record<string, unknown> = {},
  extra: Partial<DraftNode> = {},
): DraftNode {
  return {
    key,
    type: "test.echo",
    type_version: 1,
    name: `Node ${key}`,
    config,
    ...extra,
  };
}

// Only the Transform and Condition expression fields, plus the HTTP select, are raw JSONata.
const EXPRESSION_FIELDS: Record<string, readonly string[]> = {
  "transform@1": ["/expression"],
  "condition@1": ["/expression"],
  "http@1": ["/select"],
};

function expressionFieldsFor(type: string, version: number): readonly string[] {
  return EXPRESSION_FIELDS[`${type}@${version}`] ?? [];
}

function draft(nodes: DraftNode[], edges: Draft["edges"] = []): Draft {
  return { schema_version: 1, nodes, edges };
}

describe("renameNodeKey", () => {
  it("renames the node key and the edges that touch it", () => {
    const before = draft(
      [node("a"), node("b"), node("c")],
      [
        { id: "e1", from: "a", port: "main", to: "b" },
        { id: "e2", from: "b", port: "error", to: "a" },
        { id: "e3", from: "b", port: "main", to: "c" },
      ],
    );

    const after = renameNodeKey(before, "a", "fetch", expressionFieldsFor);

    expect(after.nodes.map((n) => n.key)).toEqual(["fetch", "b", "c"]);
    expect(after.edges).toEqual([
      { id: "e1", from: "fetch", port: "main", to: "b" },
      { id: "e2", from: "b", port: "error", to: "fetch" },
      { id: "e3", from: "b", port: "main", to: "c" },
    ]);
  });

  it("rewrites Template references in every string config value, nested or not", () => {
    const before = draft([
      node("a"),
      node("b", {
        url: "https://example.com/{{ steps.a.output.id }}",
        headers: { "X-Id": "{{steps.a.output.id}}" },
        items: ["{{ steps.a.output }}", "plain"],
      }),
    ]);

    const after = renameNodeKey(before, "a", "src", expressionFieldsFor);

    expect(after.nodes[1]?.config).toEqual({
      url: "https://example.com/{{ steps.src.output.id }}",
      headers: { "X-Id": "{{steps.src.output.id}}" },
      items: ["{{ steps.src.output }}", "plain"],
    });
  });

  it("rewrites the raw JSONata in expression fields, but not literal text", () => {
    const before = draft([
      node("a"),
      node("t", { expression: "steps.a.output.total" }, { type: "transform" }),
      node(
        "c",
        { expression: "steps.a.ok", label: "steps.a" },
        { type: "condition" },
      ),
    ]);

    const after = renameNodeKey(before, "a", "src", expressionFieldsFor);

    expect(after.nodes[1]?.config).toEqual({
      expression: "steps.src.output.total",
    });
    expect(after.nodes[2]?.config).toEqual({
      expression: "steps.src.ok",
      label: "steps.a",
    });
  });

  it("does not treat {{ }} inside an expression field as a Template", () => {
    const before = draft([
      node("a"),
      node(
        "t",
        { expression: `"{{ steps.a }}" & steps.a` },
        { type: "transform" },
      ),
    ]);

    const after = renameNodeKey(before, "a", "src", expressionFieldsFor);

    expect(after.nodes[1]?.config).toEqual({
      expression: `"{{ steps.a }}" & steps.src`,
    });
  });

  it("does not rename the display name, the ui position, or other fields", () => {
    const before = draft([
      node("a", {}, { name: "steps.a is the first", ui: { x: 10, y: 20 } }),
      node("b"),
    ]);

    const after = renameNodeKey(before, "a", "first", expressionFieldsFor);

    expect(after.nodes[0]).toEqual({
      key: "first",
      type: "test.echo",
      type_version: 1,
      name: "steps.a is the first",
      config: {},
      ui: { x: 10, y: 20 },
    });
  });

  it("does not change the draft it was given", () => {
    const before = draft([node("a"), node("b", { url: "{{ steps.a.x }}" })]);
    const snapshot = structuredClone(before);

    renameNodeKey(before, "a", "src", expressionFieldsFor);

    expect(before).toEqual(snapshot);
  });

  it("returns the same content when the key does not change", () => {
    const before = draft([node("a", { url: "{{ steps.a.x }}" })]);

    const after = renameNodeKey(before, "a", "a", expressionFieldsFor);

    expect(after).toEqual(before);
  });

  it("rejects a new key that does not match the key pattern", () => {
    const before = draft([node("a")]);
    for (const bad of ["Fetch", "has space", "dash-key", "", "x".repeat(41)]) {
      expect(() =>
        renameNodeKey(before, "a", bad, expressionFieldsFor),
      ).toThrow(RenameError);
    }
  });

  it("rejects a new key already used by another node", () => {
    const before = draft([node("a"), node("b")]);

    expect(() => renameNodeKey(before, "a", "b", expressionFieldsFor)).toThrow(
      RenameError,
    );
  });

  it("rejects renaming a key that is not in the draft", () => {
    const before = draft([node("a")]);

    expect(() => renameNodeKey(before, "zz", "b", expressionFieldsFor)).toThrow(
      RenameError,
    );
  });

  it("rewrites references inside a node whose type is unknown as Templates only", () => {
    const before = draft([
      node("a"),
      node(
        "x",
        { url: "{{ steps.a.x }}", expression: "steps.a" },
        { type: "mystery" },
      ),
    ]);

    const after = renameNodeKey(before, "a", "src", expressionFieldsFor);

    expect(after.nodes[1]?.config).toEqual({
      url: "{{ steps.src.x }}",
      expression: "steps.a",
    });
  });
});
