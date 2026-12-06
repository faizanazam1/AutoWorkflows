import { api, unwrap } from "./client";
import type { Draft, Page, Run, RunStep, Workflow } from "./types";

// The list and mutation routes return an untyped dict in the schema, so the casts below are
// unchecked. A typed response_model on those routes would remove them.
export const listWorkflows = (cursor?: string | null) =>
  unwrap<Page<Workflow>>(
    api.GET("/api/v1/workflows", {
      params: { query: { cursor: cursor ?? null, limit: 50 } },
    }),
  );

export const createWorkflow = (name: string) =>
  unwrap<Workflow>(api.POST("/api/v1/workflows", { body: { name } }));

export const enableWorkflow = (id: string) =>
  unwrap<Workflow>(
    api.POST("/api/v1/workflows/{workflow_id}/enable", {
      params: { path: { workflow_id: id } },
    }),
  );

export const disableWorkflow = (id: string) =>
  unwrap<Workflow>(
    api.POST("/api/v1/workflows/{workflow_id}/disable", {
      params: { path: { workflow_id: id } },
    }),
  );

export const archiveWorkflow = (id: string) =>
  unwrap<void>(
    api.DELETE("/api/v1/workflows/{workflow_id}", {
      params: { path: { workflow_id: id } },
    }),
  );

export const getWorkflow = (id: string) =>
  unwrap<Workflow>(
    api.GET("/api/v1/workflows/{workflow_id}", {
      params: { path: { workflow_id: id } },
    }),
  );

/** Saves the Draft. The server validates it, so a 422 carries the problems in `errors`. */
export const saveWorkflowDraft = (id: string, draft: Draft) =>
  unwrap<Workflow>(
    api.PATCH("/api/v1/workflows/{workflow_id}", {
      params: { path: { workflow_id: id } },
      body: { draft },
    }),
  );

/** Publishes the stored Draft as a new Workflow Version. Returns the Version. */
export const publishWorkflow = (id: string) =>
  unwrap<{ id: string; version_no: number }>(
    api.POST("/api/v1/workflows/{workflow_id}/publish", {
      params: { path: { workflow_id: id } },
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
