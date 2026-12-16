/**
 * Types shared across the editor's slots. These are the contract between the skeleton (ticket 03)
 * and the tickets that fill its slots: change them only by adding optional fields. The full guide
 * is SEAMS.md next to this file.
 */
import type { Draft, StepAttempt } from "../api/types";
import type { NodeStatus } from "./nodeStatus";

export type { NodeStatus } from "./nodeStatus";

/** What happened on one Edge in a Run (spec "Edge state"). */
export type EdgeRunState = "fired" | "skipped" | "upstream_failed";

/** What the canvas draws on one Node while a Run is shown. */
export interface NodeOverlayEntry {
  status: NodeStatus;
  /** Set on a Loop or Sub-workflow Node that started Child Runs. */
  childRuns?: { count: number; href: string };
}

/**
 * The Run playback state (ticket 06 writes it through `store.setOverlay`, ticket 04 draws it).
 * It is view state: it is never part of the Draft, and it is cleared when the Draft changes.
 */
export interface RunOverlay {
  /** The Run being shown. */
  runId: string;
  /** Per Node key. A Node with no entry reads as `idle`. */
  nodes: Readonly<Record<string, NodeOverlayEntry>>;
  /** Per Edge id. An Edge with no entry is drawn as usual. */
  edges: Readonly<Record<string, EdgeRunState>>;
  /**
   * When set, the canvas shows this graph, read-only, instead of the Draft. It is how a past Run
   * is played back on the Version it was pinned to. Null or absent: the canvas shows the Draft.
   */
  graph?: Draft | null;
}

/** One Step of the last Run, as the panel and Template autocomplete read it. */
export interface LastRunStep {
  nodeKey: string;
  runId: string;
  /** The tile status of the Step. */
  status: NodeStatus;
  input: unknown;
  output: unknown;
  error: unknown;
  /** Empty while loading or when the Step has not made an Attempt yet. */
  attempts: readonly StepAttempt[];
}

/**
 * The editor's own view state for a Workflow, kept in the browser (not in the Draft, not in the
 * undo history). Add keys as optional fields.
 */
export interface EditorViewState {
  /** Where each Trigger card sits on the canvas, by Trigger id (ticket 05). */
  triggerPositions: Readonly<Record<string, { x: number; y: number }>>;
}
