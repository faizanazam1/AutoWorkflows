import { describe, expect, it } from "vitest";
import type { ValidationIssue } from "../api/client";
import type { Draft, DraftNode, NodeTypeInfo } from "../api/types";
import {
  hasErrorEdge,
  highlightsFor,
  NODE_ERROR_PORT,
  nextNodeKey,
  toFlowEdges,
  toFlowNodes,
  withEdge,
  withNodeConfig,
  withNodePosition,
  withoutEdge,
  withoutNode,
} from "./graph";

const TRANSFORM: NodeTypeInfo = {
  type: "transform",
  type_version: 1,
  ports: ["main"],
  expression_fields: ["/expression"],
  config_schema: {},
};

const CONDITION: NodeTypeInfo = {
  type: "condition",
  type_version: 1,
  ports: ["true", "false"],
  expression_fields: ["/expression"],
  config_schema: {},
};

const LOOKUP = new Map<string, NodeTypeInfo>([
  ["transform@1", TRANSFORM],
  ["condition@1", CONDITION],
]);

function lookup(type: string, version: number): NodeTypeInfo | undefined {
  return LOOKUP.get(`${type}@${version}`);
}

function node(
  key: string,
  type = "transform",
  ui?: DraftNode["ui"],
): DraftNode {
  return { key, type, type_version: 1, config: {}, ...(ui ? { ui } : {}) };
}

const DRAFT: Draft = {
  schema_version: 1,
  nodes: [
    node("fetch", "transform", { x: 10, y: 20 }),
    node("check", "condition"),
    node("mystery", "unknown_thing"),
  ],
  edges: [
    { id: "e1", from: "fetch", port: "main", to: "check" },
    { id: "e2", from: "check", port: "true", to: "mystery" },
    { id: "e3", from: "check", port: "error", to: "fetch" },
  ],
};

describe("nextNodeKey", () => {
  it("builds a key from the type and the first free number", () => {
    expect(nextNodeKey("transform", [])).toBe("transform_1");
    expect(nextNodeKey("transform", ["transform_1", "transform_2"])).toBe(
      "transform_3",
    );
  });

  it("turns dots in a type name into underscores", () => {
    expect(nextNodeKey("test.echo", [])).toBe("test_echo_1");
  });

  it("produces keys that match the server's key pattern, however long the type", () => {
    const key = nextNodeKey("A-Very.Long.Type.Name.That.Goes.On.Forever", []);
    expect(key).toMatch(/^[a-z0-9_]{1,40}$/);
  });
});

describe("highlightsFor", () => {
  it("collects the node keys and edge ids named by the issues", () => {
    const issues: ValidationIssue[] = [
      {
        path: "/nodes/0/config/expression",
        code: "expression_syntax",
        message: "bad",
        node_key: "fetch",
      },
      {
        path: "/edges/1/port",
        code: "invalid_port",
        message: "bad port",
        edge_id: "e2",
      },
    ];

    const highlights = highlightsFor(issues);

    expect([...highlights.nodeKeys]).toEqual(["fetch"]);
    expect([...highlights.edgeIds]).toEqual(["e2"]);
  });

  it("ignores issues that name neither a node nor an edge", () => {
    const highlights = highlightsFor([
      { path: "/nodes", code: "node_count", message: "too many" },
    ]);

    expect(highlights.nodeKeys.size).toBe(0);
    expect(highlights.edgeIds.size).toBe(0);
  });
});

describe("toFlowNodes", () => {
  it("places a node at its saved ui position and others on a grid", () => {
    const flow = toFlowNodes(DRAFT, lookup, highlightsFor([]), null);

    expect(flow.find((n) => n.id === "fetch")?.position).toEqual({
      x: 10,
      y: 20,
    });
    expect(flow.find((n) => n.id === "check")?.position).toEqual({
      x: 320,
      y: 80,
    });
  });

  it("lists the declared ports and always the error port", () => {
    const flow = toFlowNodes(DRAFT, lookup, highlightsFor([]), null);

    expect(flow.find((n) => n.id === "check")?.data.ports).toEqual([
      "true",
      "false",
      NODE_ERROR_PORT,
    ]);
  });

  it("marks a node whose type is not in the catalog as unknown", () => {
    const flow = toFlowNodes(DRAFT, lookup, highlightsFor([]), null);

    expect(flow.find((n) => n.id === "mystery")?.data.known).toBe(false);
    expect(flow.find((n) => n.id === "check")?.data.known).toBe(true);
  });

  it("flags the nodes that an issue names and selects the chosen one", () => {
    const highlights = highlightsFor([
      {
        path: "/nodes/0/config",
        code: "invalid_config",
        message: "x",
        node_key: "fetch",
      },
    ]);

    const flow = toFlowNodes(DRAFT, lookup, highlights, "check");

    expect(flow.find((n) => n.id === "fetch")?.data.invalid).toBe(true);
    expect(flow.find((n) => n.id === "check")?.data.invalid).toBe(false);
    expect(flow.find((n) => n.id === "check")?.selected).toBe(true);
  });
});

describe("the Run overlay on the canvas", () => {
  it("gives every node a status, idle when no Run is shown", () => {
    const flow = toFlowNodes(DRAFT, lookup, highlightsFor([]), null);

    expect(flow.every((n) => n.data.status === "idle")).toBe(true);
  });

  it("takes each node's status and Child Runs from the overlay, and ignores unknown keys", () => {
    const flow = toFlowNodes(DRAFT, lookup, highlightsFor([]), null, {
      runId: "r1",
      nodes: {
        fetch: { status: "succeeded" },
        check: {
          status: "running",
          childRuns: { count: 3, href: "/runs?parent=r1" },
        },
        gone: { status: "failed" },
      },
      edges: {},
    });

    expect(flow.find((n) => n.id === "fetch")?.data.status).toBe("succeeded");
    expect(flow.find((n) => n.id === "check")?.data.status).toBe("running");
    expect(flow.find((n) => n.id === "check")?.data.childRuns).toEqual({
      count: 3,
      href: "/runs?parent=r1",
    });
    expect(flow.find((n) => n.id === "mystery")?.data.status).toBe("idle");
    expect(flow).toHaveLength(DRAFT.nodes.length);
  });

  it("selects several nodes at once", () => {
    const flow = toFlowNodes(DRAFT, lookup, highlightsFor([]), [
      "fetch",
      "check",
    ]);

    expect(flow.filter((n) => n.selected).map((n) => n.id)).toEqual([
      "fetch",
      "check",
    ]);
  });

  it("classes an Edge by what the Run did on it, next to an issue highlight", () => {
    const edges = toFlowEdges(
      DRAFT,
      highlightsFor([
        { path: "/edges/1", code: "x", message: "x", edge_id: "e2" },
      ]),
      { runId: "r1", nodes: {}, edges: { e1: "fired", e2: "skipped" } },
    );

    expect(edges.find((e) => e.id === "e1")?.className).toBe("aw-edge--fired");
    expect(edges.find((e) => e.id === "e2")?.className).toBe(
      "aw-edge--error aw-edge--skipped",
    );
  });
});

describe("toFlowEdges", () => {
  it("draws each Edge from its named port to the target's input", () => {
    const edges = toFlowEdges(DRAFT, highlightsFor([]));

    expect(edges.find((e) => e.id === "e2")).toMatchObject({
      source: "check",
      sourceHandle: "true",
      target: "mystery",
      targetHandle: "in",
      label: "true",
    });
  });

  it("marks only the edges an issue names", () => {
    const edges = toFlowEdges(
      DRAFT,
      highlightsFor([
        {
          path: "/edges/1/port",
          code: "invalid_port",
          message: "x",
          edge_id: "e2",
        },
      ]),
    );

    expect(edges.find((e) => e.id === "e2")?.className).toBe("aw-edge--error");
    expect(edges.find((e) => e.id === "e1")?.className).toBeUndefined();
  });
});

describe("draft edits", () => {
  it("stores a position in ui and keeps the other ui fields", () => {
    const start: Draft = {
      schema_version: 1,
      nodes: [node("a", "transform", { x: 1, y: 2, note: "kept" })],
      edges: [],
    };

    const moved = withNodePosition(start, "a", { x: 5, y: 6 });

    expect(moved.nodes[0]?.ui).toEqual({ x: 5, y: 6, note: "kept" });
    expect(start.nodes[0]?.ui).toEqual({ x: 1, y: 2, note: "kept" });
  });

  it("removing a node removes its edges in both directions", () => {
    const removed = withoutNode(DRAFT, "check");

    expect(removed.nodes.map((n) => n.key)).toEqual(["fetch", "mystery"]);
    expect(removed.edges).toEqual([]);
  });

  it("removing an edge leaves the nodes alone", () => {
    const removed = withoutEdge(DRAFT, "e2");

    expect(removed.nodes).toHaveLength(3);
    expect(removed.edges.map((e) => e.id)).toEqual(["e1", "e3"]);
  });

  it("adds an edge with the given id", () => {
    const added = withEdge(
      DRAFT,
      { from: "mystery", port: "main", to: "fetch" },
      "e9",
    );

    expect(added.edges.at(-1)).toEqual({
      id: "e9",
      from: "mystery",
      port: "main",
      to: "fetch",
    });
  });

  it("refuses a self-loop and a duplicate edge", () => {
    expect(
      withEdge(DRAFT, { from: "fetch", port: "main", to: "fetch" }, "x"),
    ).toBe(DRAFT);
    expect(
      withEdge(DRAFT, { from: "fetch", port: "main", to: "check" }, "x"),
    ).toBe(DRAFT);
  });
});

describe("withNodeConfig", () => {
  const draft: Draft = {
    schema_version: 1,
    nodes: [
      {
        key: "a",
        type: "transform",
        type_version: 1,
        config: { expression: "1" },
        ui: { x: 5, y: 6 },
      },
      { key: "b", type: "transform", type_version: 1, config: {} },
    ],
    edges: [],
  };

  it("replaces only the config of the named Node", () => {
    const next = withNodeConfig(draft, "a", { expression: "2" });
    expect(next.nodes[0]).toEqual({
      key: "a",
      type: "transform",
      type_version: 1,
      config: { expression: "2" },
      ui: { x: 5, y: 6 },
    });
    expect(next.nodes[1]).toBe(draft.nodes[1]);
  });

  it("does not change the draft it was given", () => {
    withNodeConfig(draft, "a", { expression: "2" });
    expect(draft.nodes[0]?.config).toEqual({ expression: "1" });
  });
});

describe("hasErrorEdge", () => {
  const draft: Draft = {
    schema_version: 1,
    nodes: [],
    edges: [
      { id: "e1", from: "a", port: "main", to: "b" },
      { id: "e2", from: "a", port: "error", to: "c" },
    ],
  };

  it("is true only for an Edge from the error port", () => {
    expect(hasErrorEdge(draft, "a")).toBe(true);
    expect(hasErrorEdge(draft, "b")).toBe(false);
  });
});
