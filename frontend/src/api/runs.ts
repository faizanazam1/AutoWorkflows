// Run history, actions and the dead-letter queue. The routes that return a Run or a list of
// Runs are typed by the generated schema where the backend declares a response model, and the
// rest are cast here. Keep the casts in step with api/routes/runs.py and dead_letter.py.
import { api, unwrap } from "./client";
import type {
  DeadLetterItem,
  Page,
  Run,
  RunListItem,
  RunStatus,
  RunStep,
  StepAttempt,
} from "./types";

export interface RunFilters {
  status?: RunStatus | null;
  workflowId?: string | null;
}

/** Every Run in the Workspace, newest first, optionally narrowed by status or Workflow. */
export const listRuns = (
  filters: RunFilters,
  cursor?: string | null,
): Promise<Page<RunListItem>> =>
  unwrap<Page<RunListItem>>(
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
  unwrap<Run>(
    api.GET("/api/v1/runs/{run_id}", {
      params: { path: { run_id: runId } },
    }),
  );

/** All Steps of a Run. The route returns one page; a Run's Steps always fit in it. */
export const listRunSteps = (runId: string) =>
  unwrap<{ items: RunStep[] }>(
    api.GET("/api/v1/runs/{run_id}/steps", {
      params: { path: { run_id: runId } },
    }),
  );
