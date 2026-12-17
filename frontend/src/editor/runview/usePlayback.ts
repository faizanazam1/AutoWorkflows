/**
 * Run playback: while the store's overlay names a Run, keep that Run current (read it, follow its
 * live stream) and write what it did onto the canvas through `store.setOverlay`. The Draft is
 * never touched. Mounted once, by the run overlay slot.
 *
 * Which graph the canvas shows: a Run pinned to a published Version is drawn read-only on that
 * Version's graph. A Test Run's hidden Version is not served by the API, so it is drawn on the
 * Draft. Any edit to the Draft clears the overlay (the store does that), which ends playback.
 */
import { useQueries } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router";
import {
  childRunsQueryOptions,
  isRunFinished,
  useRunVersionQuery,
  useRunViewQuery,
} from "../../api/queries/runs";
import { type StreamState, useRunStream } from "../../api/runStream";
import type { RunDetail, RunStepDetail } from "../../api/runs";
import type { Draft } from "../../api/types";
import { useEditor, useEditorState } from "../store/EditorProvider";
import {
  bodyWorkflowsOf,
  buildOverlay,
  type ChildRunsByWorkflow,
  sameOverlay,
} from "./playback";

/** What graph the Run is drawn on. */
export type PlaybackSource =
  | { kind: "draft" }
  | { kind: "version"; versionNo: number; graph: Draft }
  | { kind: "unavailable" };

export interface Playback {
  /** The Run shown, or null while the canvas is editing. */
  runId: string | null;
  run: RunDetail | undefined;
  steps: readonly RunStepDetail[];
  streamState: StreamState;
  /** True until the Run's first read answers. */
  loading: boolean;
  failed: boolean;
  /** Null until it is known. */
  source: PlaybackSource | null;
}

const NO_STEPS: readonly RunStepDetail[] = [];
const NO_CHILDREN: readonly RunDetail[] = [];

export function usePlayback(): Playback {
  const { store, workflowId } = useEditor();
  const runId = useEditorState((state) => state.overlay?.runId ?? null);
  const view = useRunViewQuery(runId);
  const run = view.data?.run;
  const steps = view.data?.steps ?? NO_STEPS;

  // Follow the stream only for a Run that was still going when it was first read.
  const [liveFor, setLiveFor] = useState<string | null>(null);
  useEffect(() => {
    if (
      runId !== null &&
      run &&
      liveFor !== runId &&
      !isRunFinished(run.status)
    ) {
      setLiveFor(runId);
    }
  }, [runId, run, liveFor]);
  const stream = useRunStream(runId ?? "", {
    enabled: runId !== null && liveFor === runId,
  });

  // A Test Run's Version is hidden, so only the others are asked for their graph.
  const versionId =
    run && run.trigger_kind !== "test" ? run.workflow_version_id : null;
  const version = useRunVersionQuery(workflowId, versionId);
  const versionSettled =
    run !== undefined &&
    (versionId === null || version.isSuccess || version.isError);
  const source: PlaybackSource | null = !versionSettled
    ? null
    : version.data
      ? {
          kind: "version",
          versionNo: version.data.version_no,
          graph: version.data.graph,
        }
      : versionId === null
        ? { kind: "draft" }
        : { kind: "unavailable" };

  // Child Runs of Loop and Sub-workflow Nodes. Their Body Workflows come from the graph shown.
  const draft = useEditorState((state) => state.draft);
  const graph = source?.kind === "version" ? source.graph : draft;
  const bodies = useMemo(() => bodyWorkflowsOf(graph), [graph]);
  const active = run !== undefined && !isRunFinished(run.status);
  const children = useQueries({
    queries: bodies.map((body) =>
      childRunsQueryOptions(body, runId ?? "", active),
    ),
    // The combined record keeps its identity while the Child Runs do not change.
    combine: (results): ChildRunsByWorkflow =>
      Object.fromEntries(
        bodies.map((body, index) => [
          body,
          results[index]?.data ?? NO_CHILDREN,
        ]),
      ),
  });

  // Write the overlay. The graph is read from the store at that moment, so a move of a Node
  // (which keeps the overlay) does not rebuild it.
  useEffect(() => {
    if (runId === null || source === null) return;
    const current = store.getState().overlay;
    if (current === null || current.runId !== runId) return;
    const next = buildOverlay({
      runId,
      steps,
      graph: source.kind === "version" ? source.graph : store.getState().draft,
      showGraph: source.kind === "version",
      children,
    });
    if (!sameOverlay(current, next)) store.setOverlay(next);
  }, [store, runId, source, steps, children]);

  // Clicking a Node while a Run is shown opens its Step data in the panel. Starting a Run does not:
  // the Node that was already selected stays selected, and it must not slide the panel over the
  // canvas the moment the playback begins.
  useEffect(() => {
    let previous: string | null = null;
    let shown = false;
    return store.subscribe(() => {
      const state = store.getState();
      const overlayShown = state.overlay !== null;
      const key =
        overlayShown && state.selection.nodeKeys.length === 1
          ? state.selection.nodeKeys[0]
          : null;
      if (key !== null && key !== previous && shown) store.openNode(key);
      previous = key;
      shown = overlayShown;
    });
  }, [store]);

  return {
    runId,
    run,
    steps,
    streamState: stream.state,
    loading: runId !== null && view.isPending,
    failed: runId !== null && view.isError,
    source,
  };
}

/** `?run=<id>` on the editor URL opens that Run on the canvas once, then drops the parameter. */
export function useOpenRunFromUrl(): void {
  const { store } = useEditor();
  const [params, setParams] = useSearchParams();
  const wanted = params.get("run");
  useEffect(() => {
    if (wanted === null) return;
    store.setOverlay({ runId: wanted, nodes: {}, edges: {} });
    const next = new URLSearchParams(params);
    next.delete("run");
    setParams(next, { replace: true });
  }, [wanted, params, setParams, store]);
}
