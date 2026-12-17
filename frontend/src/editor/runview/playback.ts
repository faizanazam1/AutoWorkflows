/**
 * Pure helpers that turn a Run's Steps into the canvas overlay (node statuses, fired Edges, Child
 * Run counts), and compare a Run's graph with the Draft. No React, no network.
 */
import type { RunDetail, RunStepDetail } from "../../api/runs";
import type { Draft } from "../../api/types";
import { nodeStatusFromStep } from "../nodeStatus";
import type { EdgeRunState, NodeOverlayEntry, RunOverlay } from "../seams";

/** Node types that start Child Runs, and the config field that names their Body Workflow. */
export const CHILD_RUN_NODE_TYPES: ReadonlySet<string> = new Set([
  "loop",
  "subworkflow",
]);

const EDGE_STATES: ReadonlySet<string> = new Set([
  "fired",
  "skipped",
  "upstream_failed",
]);

/** The Body Workflow a Loop or Sub-workflow Node runs, when its config names one literally. */
export function bodyWorkflowOf(node: Draft["nodes"][number]): string | null {
  if (!CHILD_RUN_NODE_TYPES.has(node.type)) return null;
  const id = node.config.workflow_id;
  return typeof id === "string" && id !== "" ? id : null;
}

/** The Body Workflows a graph's Loop and Sub-workflow Nodes use, each once. */
export function bodyWorkflowsOf(graph: Draft): string[] {
  const ids = new Set<string>();
  for (const node of graph.nodes) {
    const id = bodyWorkflowOf(node);
    if (id !== null) ids.add(id);
  }
  return [...ids];
}

/** Child Runs found for each Body Workflow, by Body Workflow id. */
export type ChildRunsByWorkflow = Readonly<
  Record<string, readonly RunDetail[]>
>;

export interface OverlayInput {
  runId: string;
  steps: readonly RunStepDetail[];
  /** The graph the overlay is drawn on: the Draft, or the Version the Run was pinned to. */
  graph: Draft;
  /** Set when the canvas should show `graph` read-only instead of the Draft. */
  showGraph: boolean;
  children: ChildRunsByWorkflow;
}

/**
 * The overlay for one Run. Each Step gives its Node a status. Each Step also carries the states of
 * the Edges that arrive at it, so the union of those is every Edge the Run touched: fired Edges
 * are highlighted and skipped or upstream-failed ones are dimmed.
 */
export function buildOverlay(input: OverlayInput): RunOverlay {
  const nodes: Record<string, NodeOverlayEntry> = {};
  const edges: Record<string, EdgeRunState> = {};
  const byKey = new Map(input.graph.nodes.map((node) => [node.key, node]));

  for (const step of input.steps) {
    const entry: NodeOverlayEntry = {
      status: nodeStatusFromStep(step.status),
    };
    const node = byKey.get(step.node_key);
    const body = node === undefined ? null : bodyWorkflowOf(node);
    if (body !== null) {
      const mine = (input.children[body] ?? []).filter(
        (child) => child.parent_step_id === step.id,
      );
      if (mine.length > 0) {
        entry.childRuns = {
          count: mine.length,
          href:
            mine.length === 1
              ? `/runs/${mine[0].id}`
              : `/runs?workflow=${encodeURIComponent(body)}&parent=${encodeURIComponent(input.runId)}`,
        };
      }
    }
    nodes[step.node_key] = entry;
    for (const [edgeId, state] of Object.entries(step.edge_states ?? {})) {
      if (EDGE_STATES.has(state)) edges[edgeId] = state as EdgeRunState;
    }
  }

  return {
    runId: input.runId,
    nodes,
    edges,
    graph: input.showGraph ? input.graph : null,
  };
}

/** True when two overlays would draw the same thing, so the store need not be told again. */
export function sameOverlay(a: RunOverlay | null, b: RunOverlay): boolean {
  return a !== null && JSON.stringify(a) === JSON.stringify(b);
}

/** A graph without Node positions, in a fixed order, so two graphs compare by content. */
function structure(graph: Draft): string {
  const nodes = [...graph.nodes]
    .sort((x, y) => x.key.localeCompare(y.key))
    .map(({ ui: _ui, ...rest }) => rest);
  const edges = [...graph.edges].sort((x, y) => x.id.localeCompare(y.id));
  return JSON.stringify({ nodes, edges });
}

/** True when two graphs have the same Nodes, config and Edges. Positions do not count. */
export function sameGraph(a: Draft, b: Draft): boolean {
  return structure(a) === structure(b);
}

/** Node keys that Steps ran on but the graph no longer has. */
export function missingNodeKeys(
  steps: readonly RunStepDetail[],
  graph: Draft,
): string[] {
  const keys = new Set(graph.nodes.map((node) => node.key));
  return [
    ...new Set(
      steps.map((step) => step.node_key).filter((key) => !keys.has(key)),
    ),
  ];
}
