import { describe, expect, it } from "vitest";
import {
  activePlaceholder,
  suggestionsFor,
  templateRoots,
} from "./autocomplete";

describe("templateRoots", () => {
  it("offers trigger and steps.<key>.output for each ancestor, in key order", () => {
    expect(templateRoots(["b", "a"])).toEqual([
      "steps.a.output",
      "steps.b.output",
      "trigger",
    ]);
  });
});

describe("activePlaceholder", () => {
  it("finds the token typed after an open {{", () => {
    const text = "hi {{ steps.a";
    expect(activePlaceholder(text, text.length)).toEqual({
      start: text.length - "steps.a".length,
      token: "steps.a",
    });
  });

  it("is empty right after {{ and a space", () => {
    expect(activePlaceholder("{{ ", 3)?.token).toBe("");
  });

  it("is null outside any placeholder", () => {
    expect(activePlaceholder("plain text steps.a", 18)).toBeNull();
  });

  it("is null after a placeholder has closed", () => {
    const text = "{{ trigger }} more";
    expect(activePlaceholder(text, text.length)).toBeNull();
  });
});

describe("suggestionsFor", () => {
  it("lists only the roots that start with the typed token", () => {
    expect(suggestionsFor(["a", "b"], "steps.")).toEqual([
      "steps.a.output",
      "steps.b.output",
    ]);
  });

  it("does not offer a non-ancestor, so only ancestors appear", () => {
    expect(suggestionsFor(["a"], "steps.")).not.toContain("steps.d.output");
  });

  it("offers trigger for a token that starts with t", () => {
    expect(suggestionsFor(["a"], "t")).toEqual(["trigger"]);
  });

  it("offers nothing that is already typed exactly", () => {
    expect(suggestionsFor(["a"], "trigger")).toEqual([]);
  });
});
