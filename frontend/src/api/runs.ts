// Run history, actions and the dead-letter queue. The routes that return a Run or a list of
// Runs are typed by the generated schema where the backend declares a response model, and the
// rest are cast here. Keep the casts in step with api/routes/runs.py and dead_letter.py.
import { api, unwrap } from "./client";
import type {
  DeadLetterItem,
  Draft,
  Page,
  Run,
  RunListItem,
  RunStatus,
  RunStep,
  StepAttempt,
} from "./types";

/**
 * What a Run's Edges did, as the engine records it on the target Step: Edge id -> state. The state
 * is one of fired, skipped or upstream_failed.
 */
export type EdgeStates = Readonly<Record<string, string>>;

/**
 * A Step as GET /runs/{id}/steps returns it. `edge_states` is what the canvas playback reads: the
 * states of the Edges that arrive at this Step. Optional because older rows and tests may lack it.
 */
export interface RunStepDetail extends RunStep {
  edge_states?: EdgeStates;
  reused_from_step_id?: string | null;
}

/**
 * A Run with its place in a parent Run. A Child Run (a Loop item or a Sub-workflow) names its
 * parent Run and the parent's Step. Hand-written: the run routes return a dict.
 */
export interface RunDetail extends Run {
  parent_run_id?: string | null;
  parent_step_id?: string | null;
  item_index?: number | null;
  depth?: number;
}

/** The trigger kinds a Run can have, as the API names them. */
export const TRIGGER_KINDS = [
  "manual",
  "webhook",
  "cron",
  "poll",
  "error_workflow",
  "child",
  "test",
  "replay",
  "rerun",
] as const;
export type TriggerKind = (typeof TRIGGER_KINDS)[number];

/** A row of GET /runs: a Run with its Workflow's name and its place in a parent Run. */
export type RunListRow = RunListItem & RunDetail;

export interface RunFilters {
  status?: RunStatus | null;
  workflowId?: string | null;
}

/** Every Run in the Workspace, newest first, optionally narrowed by status or Workflow. */
export const listRuns = (
  filters: RunFilters,
  cursor?: string | null,
): Promise<Page<RunListRow>> =>
  unwrap<Page<RunListRow>>(
    api.GET("/api/v1/runs", {
      params: {
        query: {
          cursor: cursor ?? null,
          limit: 50,
          status: filters.status ?? null,
          workflow_id: filters.workflowId ?? null,
        },
      },
    }),
  );

export const cancelRun = (runId: string) =>
  unwrap<Run>(
    api.POST("/api/v1/runs/{run_id}/cancel", {
      params: { path: { run_id: runId } },
    }),
  );

/** Replays a failed or cancelled Run. `fromNodeKey` picks where the Replay starts. */
export const replayRun = (runId: string, fromNodeKey: string | null) =>
  unwrap<Run>(
    api.POST("/api/v1/runs/{run_id}/replay", {
      params: { path: { run_id: runId } },
      body: fromNodeKey === null ? null : { from_node_key: fromNodeKey },
    }),
  );

/** Re-runs a finished Run with its original payload on the Workflow's current Version. */
export const rerunRun = (runId: string) =>
  unwrap<Run>(
    api.POST("/api/v1/runs/{run_id}/rerun", {
      params: { path: { run_id: runId } },
    }),
  );

export const listStepAttempts = (runId: string, stepId: string) =>
  unwrap<Page<StepAttempt>>(
    api.GET("/api/v1/runs/{run_id}/steps/{step_id}/attempts", {
      params: { path: { run_id: runId, step_id: stepId } },
    }),
  );

/** Failed Runs' unhandled failures that no Replay has been made of. */
export const listDeadLetter = (cursor?: string | null) =>
  unwrap<Page<DeadLetterItem>>(
    api.GET("/api/v1/dead-letter", {
      params: { query: { cursor: cursor ?? null, limit: 50 } },
    }),
  );

/** Starts a Test Run of the stored Draft (ticket 46). The server returns the Run, 201. */
export const startTestRun = (id: string, payload: Record<string, unknown>) =>
  unwrap<Run>(
    api.POST("/api/v1/workflows/{workflow_id}/test-runs", {
      params: { path: { workflow_id: id } },
      body: { payload },
    }),
  );

export const getRun = (runId: string) =>
  unwrap<RunDetail>(
    api.GET("/api/v1/runs/{run_id}", {
      params: { path: { run_id: runId } },
    }),
  );

/** All Steps of a Run. The route returns one page; a Run's Steps always fit in it. */
export const listRunSteps = (runId: string) =>
  unwrap<{ items: RunStepDetail[] }>(
    api.GET("/api/v1/runs/{run_id}/steps", {
      params: { path: { run_id: runId } },
    }),
  );

/** Runs of one Workflow, newest first. `triggerKind` narrows the list on the server. */
export const listWorkflowRuns = (
  workflowId: string,
  options: {
    cursor?: string | null;
    limit?: number;
    triggerKind?: TriggerKind | null;
  } = {},
) =>
  unwrap<Page<RunDetail>>(
    api.GET("/api/v1/workflows/{workflow_id}/runs", {
      params: {
        path: { workflow_id: workflowId },
        query: {
          cursor: options.cursor ?? null,
          limit: options.limit ?? 50,
          trigger_kind: options.triggerKind ?? null,
        },
      },
    }),
  );

/** A published Version with its graph: what a past Run played on. Test Versions are not served. */
export interface RunVersion {
  id: string;
  version_no: number;
  graph: Draft;
  is_active: boolean;
}

export const getRunVersion = (workflowId: string, versionId: string) =>
  unwrap<RunVersion>(
    api.GET("/api/v1/workflows/{workflow_id}/versions/{version_id}", {
      params: { path: { workflow_id: workflowId, version_id: versionId } },
    }),
  );
