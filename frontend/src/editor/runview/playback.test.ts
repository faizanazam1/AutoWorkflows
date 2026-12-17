import { describe, expect, it } from "vitest";
import type { RunDetail, RunStepDetail } from "../../api/runs";
import type { Draft } from "../../api/types";
import { buildOverlay, missingNodeKeys, sameGraph } from "./playback";

const BODY = "11111111-1111-4111-8111-111111111111";

const GRAPH: Draft = {
  schema_version: 1,
  nodes: [
    {
      key: "start",
      type: "transform",
      type_version: 1,
      config: {},
      ui: { x: 0, y: 0 },
    },
    {
      key: "each",
      type: "loop",
      type_version: 1,
      config: { workflow_id: BODY },
      ui: { x: 1, y: 1 },
    },
  ],
  edges: [{ id: "e1", from: "start", port: "main", to: "each" }],
};

function step(
  overrides: Partial<RunStepDetail> & Pick<RunStepDetail, "id" | "node_key">,
): RunStepDetail {
  return {
    node_type: "transform",
    status: "succeeded",
    attempt: 1,
    input: null,
    output: null,
    error: null,
    emitted_port: null,
    handled: false,
    started_at: null,
    finished_at: null,
    ...overrides,
  };
}

function child(id: string, parentStep: string): RunDetail {
  return { id, parent_step_id: parentStep, parent_run_id: "r1" } as RunDetail;
}

describe("buildOverlay", () => {
  it("gives Nodes their status, collects Edge states from the target Steps and ignores unknown states", () => {
    const overlay = buildOverlay({
      runId: "r1",
      graph: GRAPH,
      showGraph: false,
      children: {},
      steps: [
        step({ id: "s1", node_key: "start", status: "upstream_failed" }),
        step({
          id: "s2",
          node_key: "each",
          status: "waiting",
          edge_states: { e1: "fired", e9: "weird" },
        }),
      ],
    });

    expect(overlay.nodes.start.status).toBe("skipped");
    expect(overlay.nodes.each.status).toBe("waiting");
    expect(overlay.edges).toEqual({ e1: "fired" });
    expect(overlay.graph).toBeNull();
  });

  it("counts a Loop Node's Child Runs by the Step they belong to, with a link", () => {
    const one = buildOverlay({
      runId: "r1",
      graph: GRAPH,
      showGraph: true,
      children: { [BODY]: [child("c1", "s2")] },
      steps: [step({ id: "s2", node_key: "each", node_type: "loop" })],
    });
    expect(one.nodes.each.childRuns).toEqual({ count: 1, href: "/runs/c1" });
    expect(one.graph).toBe(GRAPH);

    const many = buildOverlay({
      runId: "r1",
      graph: GRAPH,
      showGraph: false,
      children: {
        [BODY]: [child("c1", "s2"), child("c2", "s2"), child("c3", "other")],
      },
      steps: [step({ id: "s2", node_key: "each", node_type: "loop" })],
    });
    expect(many.nodes.each.childRuns?.count).toBe(2);
    expect(many.nodes.each.childRuns?.href).toBe(
      `/runs?workflow=${BODY}&parent=r1`,
    );
  });
});

describe("comparing graphs", () => {
  it("ignores positions but not config", () => {
    const moved: Draft = {
      ...GRAPH,
      nodes: GRAPH.nodes.map((node) => ({ ...node, ui: { x: 9, y: 9 } })),
    };
    expect(sameGraph(GRAPH, moved)).toBe(true);
    const edited: Draft = {
      ...GRAPH,
      nodes: [{ ...GRAPH.nodes[0], config: { a: 1 } }, GRAPH.nodes[1]],
    };
    expect(sameGraph(GRAPH, edited)).toBe(false);
  });

  it("names the Step Nodes the graph no longer has", () => {
    expect(
      missingNodeKeys(
        [
          step({ id: "s", node_key: "gone" }),
          step({ id: "t", node_key: "start" }),
        ],
        GRAPH,
      ),
    ).toEqual(["gone"]);
  });
});
