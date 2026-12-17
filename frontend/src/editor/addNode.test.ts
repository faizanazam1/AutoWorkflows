import { describe, expect, it } from "vitest";
import type { Draft, NodeTypeInfo } from "../api/types";
import { addNodeToDraft, COLUMN_PITCH } from "./addNode";

const TRANSFORM: NodeTypeInfo = {
  type: "transform",
  type_version: 1,
  ports: ["main"],
  expression_fields: [],
  config_schema: {},
};
const CONDITION: NodeTypeInfo = {
  type: "condition",
  type_version: 1,
  ports: ["true", "false"],
  expression_fields: [],
  config_schema: {},
};

function node(key: string, x: number, y: number) {
  return {
    key,
    type: "transform",
    type_version: 1,
    config: {},
    ui: { x, y },
  };
}

function ids() {
  let n = 0;
  return () => `e${++n}`;
}

const TWO: Draft = {
  schema_version: 1,
  nodes: [node("a", 0, 0), node("b", 600, 0)],
  edges: [{ id: "old", from: "a", port: "main", to: "b" }],
};

describe("addNodeToDraft", () => {
  it("connects a new Node to the port the plus came from, to its right", () => {
    const result = addNodeToDraft(
      { ...TWO, edges: [] },
      TRANSFORM,
      { source: { kind: "port", nodeKey: "b", port: "main" } },
      ids(),
    );

    expect(result.key).toBe("transform_1");
    expect(result.draft.edges).toEqual([
      { id: "e1", from: "b", port: "main", to: "transform_1" },
    ]);
    const added = result.draft.nodes.find((n) => n.key === "transform_1");
    expect(added?.ui).toEqual({ x: 600 + COLUMN_PITCH, y: 0 });
  });

  it("connects from the error port when that is where the plus was", () => {
    const result = addNodeToDraft(
      { ...TWO, edges: [] },
      TRANSFORM,
      { source: { kind: "port", nodeKey: "a", port: "error" } },
      ids(),
    );

    expect(result.draft.edges[0]).toMatchObject({
      from: "a",
      port: "error",
      to: result.key,
    });
    const added = result.draft.nodes.find((n) => n.key === result.key);
    expect(added?.ui?.y).toBeGreaterThan(0);
  });

  it("splits an Edge in two when inserting on it", () => {
    const result = addNodeToDraft(
      TWO,
      CONDITION,
      { source: { kind: "edge", edgeId: "old" } },
      ids(),
    );

    expect(result.draft.edges.map((e) => e.id)).not.toContain("old");
    expect(result.draft.edges).toEqual([
      { id: "e1", from: "a", port: "main", to: "condition_1" },
      { id: "e2", from: "condition_1", port: "true", to: "b" },
    ]);
  });

  it("makes room by moving the Nodes after the Edge when they sit too close", () => {
    const close: Draft = {
      ...TWO,
      nodes: [node("a", 0, 0), node("b", 220, 0), node("c", 440, 0)],
      edges: [
        { id: "old", from: "a", port: "main", to: "b" },
        { id: "next", from: "b", port: "main", to: "c" },
      ],
    };

    const result = addNodeToDraft(
      close,
      TRANSFORM,
      { source: { kind: "edge", edgeId: "old" } },
      ids(),
    );

    const x = (key: string) =>
      result.draft.nodes.find((n) => n.key === key)?.ui?.x as number;
    expect(x("a")).toBe(0);
    expect(x(result.key)).toBe(COLUMN_PITCH);
    expect(x("b")).toBe(2 * COLUMN_PITCH);
    expect(x("c")).toBe(2 * COLUMN_PITCH + 220);
  });

  it("adds an unconnected Node at the given position", () => {
    const result = addNodeToDraft(
      TWO,
      TRANSFORM,
      { source: { kind: "free" }, position: { x: 12, y: 34 } },
      ids(),
    );

    expect(result.draft.edges).toEqual(TWO.edges);
    expect(result.draft.nodes.at(-1)?.ui).toEqual({ x: 12, y: 34 });
  });

  it("changes nothing when the source is gone", () => {
    const result = addNodeToDraft(
      TWO,
      TRANSFORM,
      { source: { kind: "port", nodeKey: "zzz", port: "main" } },
      ids(),
    );

    expect(result).toEqual({ draft: TWO, key: "" });
  });
});
