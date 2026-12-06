import { describe, expect, it } from "vitest";
import type { Draft } from "../api/types";
import { ancestorKeys } from "./ancestors";

function draft(edges: [string, string][], keys: string[]): Draft {
  return {
    schema_version: 1,
    nodes: keys.map((key) => ({
      key,
      type: "transform",
      type_version: 1,
      config: {},
    })),
    edges: edges.map(([from, to], i) => ({
      id: `e${i}`,
      from,
      port: "main",
      to,
    })),
  };
}

describe("ancestorKeys", () => {
  it("returns every Node with a path to the node, transitively", () => {
    const d = draft(
      [
        ["a", "b"],
        ["b", "c"],
      ],
      ["a", "b", "c"],
    );
    expect(ancestorKeys(d, "c").sort()).toEqual(["a", "b"]);
  });

  it("leaves out Nodes that are not upstream, including siblings and descendants", () => {
    const d = draft(
      [
        ["a", "b"],
        ["b", "c"],
        ["c", "d"],
        ["x", "y"],
      ],
      ["a", "b", "c", "d", "x", "y"],
    );
    expect(ancestorKeys(d, "b")).toEqual(["a"]);
  });

  it("has no ancestors for a Node with no incoming Edge", () => {
    expect(ancestorKeys(draft([["a", "b"]], ["a", "b"]), "a")).toEqual([]);
  });

  it("follows Edges from every branch, so a join sees both sides", () => {
    const d = draft(
      [
        ["a", "c"],
        ["b", "c"],
      ],
      ["a", "b", "c"],
    );
    expect(ancestorKeys(d, "c").sort()).toEqual(["a", "b"]);
  });

  it("does not list the node itself when the graph has a cycle", () => {
    const d = draft(
      [
        ["a", "b"],
        ["b", "a"],
      ],
      ["a", "b"],
    );
    expect(ancestorKeys(d, "a")).toEqual(["b"]);
  });

  it("returns nothing for an unknown key", () => {
    expect(ancestorKeys(draft([["a", "b"]], ["a", "b"]), "zz")).toEqual([]);
  });
});
