import { describe, expect, it } from "vitest";
import { UNDEFINED } from "./evaluate";
import {
  ampersandWarning,
  placeholdersOf,
  renderTemplate,
  splitTemplate,
  syntaxProblem,
} from "./template";

describe("placeholdersOf", () => {
  it("finds each closed placeholder with its trimmed source", () => {
    const found = placeholdersOf(
      "hi {{ trigger.name }} and {{steps.a.output}}",
    );
    expect(found.map((p) => p.source)).toEqual([
      "trigger.name",
      "steps.a.output",
    ]);
  });

  it("ignores an unclosed placeholder", () => {
    expect(placeholdersOf("hi {{ trigger.name")).toEqual([]);
  });

  it("does not end a placeholder at a brace inside a string literal", () => {
    const found = placeholdersOf('{{ "}}" & x }}');
    expect(found).toHaveLength(1);
    expect(found[0]?.source).toBe('"}}" & x');
  });
});

describe("splitTemplate", () => {
  it("splits text and placeholders in order", () => {
    expect(splitTemplate("a {{ x }} b")).toEqual([
      { kind: "text", text: "a " },
      { kind: "placeholder", source: "x" },
      { kind: "text", text: " b" },
    ]);
  });
});

describe("syntaxProblem", () => {
  it("returns nothing for a valid expression", () => {
    expect(syntaxProblem("steps.a.output")).toBeNull();
  });

  it("returns a message for a syntax error", () => {
    expect(syntaxProblem("steps.a.output +")).toEqual(expect.any(String));
  });
});

describe("ampersandWarning", () => {
  it("warns when a step output is concatenated with &", () => {
    expect(ampersandWarning('steps.a.output & "!"')).toMatch(/null/);
  });

  it("warns for a trigger field concatenated with &", () => {
    expect(ampersandWarning('"hi " & trigger.name')).not.toBeNull();
  });

  it("does not warn when only literals are concatenated", () => {
    expect(ampersandWarning('"a" & "b"')).toBeNull();
  });

  it("does not warn when the nullable value is defaulted with ?:", () => {
    expect(ampersandWarning('(steps.a.output ?: "") & "!"')).toBeNull();
  });

  it("does not treat an & inside a string literal as concatenation", () => {
    expect(ampersandWarning('steps.a.output = "x & y"')).toBeNull();
  });

  it("does not warn when there is no & operator", () => {
    expect(ampersandWarning("steps.a.output")).toBeNull();
  });
});

describe("renderTemplate", () => {
  const sample = { trigger: {}, steps: { a: { output: null } } };

  it("shows null and undefined clearly for an empty sample", async () => {
    const preview = await renderTemplate(
      "{{ steps.a.output }} / {{ trigger.name }}",
      sample,
    );
    expect(preview.placeholders.map((p) => p.display)).toEqual([
      "null",
      "undefined",
    ]);
    expect(preview.text).toBeNull();
    expect(preview.problems).toEqual(["template_undefined"]);
  });

  it("interpolates objects as compact JSON and null as an empty string", async () => {
    const input = { trigger: { n: 2, obj: { k: "v" }, nothing: null } };
    const preview = await renderTemplate(
      "n={{ trigger.n }} obj={{ trigger.obj }} nothing=[{{ trigger.nothing }}]",
      input,
    );
    expect(preview.text).toBe('n=2 obj={"k":"v"} nothing=[]');
    expect(preview.problems).toEqual([]);
  });

  it("keeps the JSON type when the field is only one placeholder", async () => {
    const preview = await renderTemplate("{{ trigger.n }}", {
      trigger: { n: 2 },
    });
    expect(preview.single).toBe(2);
    expect(preview.text).toBe("2");
  });

  it("reports a syntax error in a placeholder without evaluating the rest", async () => {
    const preview = await renderTemplate("{{ steps.a. }}", sample);
    expect(preview.placeholders[0]?.problem).toBe("expression_syntax");
    expect(preview.text).toBeNull();
  });

  it("returns the undefined sentinel for a missing path", async () => {
    const preview = await renderTemplate("{{ trigger.x }}", sample);
    expect(preview.placeholders[0]?.value).toBe(UNDEFINED);
  });
});
