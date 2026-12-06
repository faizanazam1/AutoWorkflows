import { api, unwrap } from "./client";
import type { Page, Workflow } from "./types";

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
