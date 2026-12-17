import { describe, expect, it } from "vitest";
import type { Draft } from "../api/types";
import { nodePosition } from "./graph";
import { TILE_BOX, tidyLayout, withDefaultPositions } from "./layout";

function node(key: string, x = 0, y = 0) {
  return {
    key,
    type: "transform",
    type_version: 1,
    config: {},
    ui: { x, y },
  };
}

const MESSY: Draft = {
  schema_version: 1,
  nodes: [
    node("start"),
    node("check"),
    node("yes"),
    node("no"),
    node("end"),
    node("alone"),
  ],
  edges: [
    { id: "1", from: "start", port: "main", to: "check" },
    { id: "2", from: "check", port: "true", to: "yes" },
    { id: "3", from: "check", port: "false", to: "no" },
    { id: "4", from: "yes", port: "main", to: "end" },
    { id: "5", from: "no", port: "main", to: "end" },
  ],
};

describe("tidyLayout", () => {
  it("lays Nodes out left to right, so every Edge points right", () => {
    const tidy = tidyLayout(MESSY);
    const x = (key: string) =>
      nodePosition(tidy.nodes.find((n) => n.key === key) as never, 0).x;

    for (const edge of MESSY.edges) {
      expect(x(edge.to)).toBeGreaterThan(x(edge.from));
    }
  });

  it("leaves no two tiles overlapping", () => {
    const tidy = tidyLayout(MESSY);
    const boxes = tidy.nodes.map((n, i) => nodePosition(n, i));

    for (let i = 0; i < boxes.length; i++) {
      for (let j = i + 1; j < boxes.length; j++) {
        const a = boxes[i] as { x: number; y: number };
        const b = boxes[j] as { x: number; y: number };
        const apartX = Math.abs(a.x - b.x) >= TILE_BOX.width;
        const apartY = Math.abs(a.y - b.y) >= TILE_BOX.height;
        expect(apartX || apartY, `${i} and ${j}`).toBe(true);
      }
    }
  });

  it("changes only positions and keeps the graph", () => {
    const tidy = tidyLayout(MESSY);

    expect(tidy.edges).toEqual(MESSY.edges);
    expect(tidy.nodes.map((n) => n.key)).toEqual(MESSY.nodes.map((n) => n.key));
  });

  it("returns an empty Draft as it is", () => {
    const empty: Draft = { schema_version: 1, nodes: [], edges: [] };
    expect(tidyLayout(empty)).toBe(empty);
  });
});

describe("withDefaultPositions", () => {
  const bare = (key: string) => ({
    key,
    type: "transform",
    type_version: 1,
    config: {},
  });

  it("lays out Nodes that have no position so branches do not share a row", () => {
    const draft: Draft = {
      schema_version: 1,
      nodes: [bare("check"), bare("large"), bare("small"), bare("merge")],
      edges: [
        { id: "1", from: "check", port: "true", to: "large" },
        { id: "2", from: "check", port: "false", to: "small" },
        { id: "3", from: "large", port: "main", to: "merge" },
        { id: "4", from: "small", port: "main", to: "merge" },
      ],
    };
    const placed = withDefaultPositions(draft);
    const at = (i: number) =>
      nodePosition(placed.nodes[i] as (typeof placed.nodes)[number], i);
    expect(at(1).x).toBe(at(2).x);
    expect(at(1).y).not.toBe(at(2).y);
    expect(at(3).x).toBeGreaterThan(at(1).x);
  });

  it("keeps saved positions and returns the same Draft when nothing is missing", () => {
    expect(withDefaultPositions(MESSY)).toBe(MESSY);
    const mixed: Draft = {
      ...MESSY,
      nodes: [{ ...bare("start") }, ...MESSY.nodes.slice(1)],
    };
    const placed = withDefaultPositions(mixed);
    expect(placed.nodes[1]).toBe(mixed.nodes[1]);
  });
});
