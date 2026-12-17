import { describe, expect, it } from "vitest";
import type { Draft } from "../api/types";
import {
  copySelection,
  deleteSelection,
  parseClipboard,
  pasteIntoDraft,
  serializeClipboard,
} from "./clipboard";

function node(key: string, config: Record<string, unknown> = {}, x = 0) {
  return {
    key,
    type: "transform",
    type_version: 1,
    config,
    ui: { x, y: 0 },
  };
}

const DRAFT: Draft = {
  schema_version: 1,
  nodes: [
    node("a", { expression: "trigger.x" }),
    node(
      "b",
      { message: "got {{ steps.a.output }} and {{ steps.z.output }}" },
      220,
    ),
    node("c", {}, 440),
  ],
  edges: [
    { id: "e1", from: "a", port: "main", to: "b" },
    { id: "e2", from: "b", port: "main", to: "c" },
  ],
};

const FIELDS = (type: string) => (type === "transform" ? ["/expression"] : []);
const ids = () => {
  let n = 0;
  return () => `new${++n}`;
};

describe("the clipboard", () => {
  it("copies the selected Nodes and the Edges between them only", () => {
    const payload = copySelection(DRAFT, ["a", "b"]);

    expect(payload?.nodes.map((n) => n.key)).toEqual(["a", "b"]);
    expect(payload?.edges.map((e) => e.id)).toEqual(["e1"]);
    expect(copySelection(DRAFT, [])).toBeNull();
  });

  it("round-trips through text and refuses other text", () => {
    const payload = copySelection(DRAFT, ["a"]);
    if (!payload) throw new Error("nothing copied");

    expect(parseClipboard(serializeClipboard(payload))).toEqual(payload);
    expect(parseClipboard("hello")).toBeNull();
    expect(parseClipboard('{"kind":"other"}')).toBeNull();
  });

  it("pastes with fresh keys, rewriting Templates that name a copied Node", () => {
    const payload = copySelection(DRAFT, ["a", "b"]);
    if (!payload) throw new Error("nothing copied");

    const result = pasteIntoDraft(
      DRAFT,
      payload,
      FIELDS,
      { x: 40, y: 40 },
      ids(),
    );

    expect(result.keys).toEqual(["a_1", "b_1"]);
    const pasted = result.draft.nodes.find((n) => n.key === "b_1");
    // The copy of `a` is referenced; `z` was never copied and stays as it was.
    expect(pasted?.config.message).toBe(
      "got {{ steps.a_1.output }} and {{ steps.z.output }}",
    );
    expect(result.draft.edges.at(-1)).toEqual({
      id: "new1",
      from: "a_1",
      port: "main",
      to: "b_1",
    });
    expect(pasted?.ui).toEqual({ x: 260, y: 40 });
    // The originals are untouched.
    expect(result.draft.nodes.slice(0, 3)).toEqual(DRAFT.nodes);
  });

  it("keeps a key that is free, which is the case pasting into another Workflow", () => {
    const payload = copySelection(DRAFT, ["a", "b"]);
    if (!payload) throw new Error("nothing copied");
    const other: Draft = { schema_version: 1, nodes: [], edges: [] };

    const result = pasteIntoDraft(
      other,
      payload,
      FIELDS,
      { x: 0, y: 0 },
      ids(),
    );

    expect(result.keys).toEqual(["a", "b"]);
    expect(result.draft.nodes[1]?.config.message).toBe(
      "got {{ steps.a.output }} and {{ steps.z.output }}",
    );
  });

  it("does not mix up keys when a copy takes another copied Node's name", () => {
    const draft: Draft = {
      schema_version: 1,
      nodes: [node("n_1", {}), node("n_2", { message: "{{ steps.n_1.out }}" })],
      edges: [],
    };
    const payload = copySelection(draft, ["n_1", "n_2"]);
    if (!payload) throw new Error("nothing copied");

    const result = pasteIntoDraft(
      draft,
      payload,
      FIELDS,
      { x: 0, y: 0 },
      ids(),
    );

    expect(result.keys).toEqual(["n_3", "n_4"]);
    expect(result.draft.nodes.at(-1)?.config.message).toBe(
      "{{ steps.n_3.out }}",
    );
  });

  it("deletes Nodes with their Edges, and Edges alone, in one Draft", () => {
    const withoutB = deleteSelection(DRAFT, ["b"], []);
    expect(withoutB.nodes.map((n) => n.key)).toEqual(["a", "c"]);
    expect(withoutB.edges).toEqual([]);

    const withoutEdge = deleteSelection(DRAFT, [], ["e1"]);
    expect(withoutEdge.edges.map((e) => e.id)).toEqual(["e2"]);
    expect(withoutEdge.nodes).toHaveLength(3);
  });
});
