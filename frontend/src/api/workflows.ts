import { api, unwrap } from "./client";
import type { components } from "./schema";
import type {
  BodyUpdate,
  Draft,
  Page,
  Workflow,
  WorkflowVersion,
} from "./types";

type Schemas = components["schemas"];

export type WorkflowOverview = Schemas["WorkflowOverview"];
export type WorkflowOverviewItem = Schemas["WorkflowOverviewItem"];
export type OverviewStats = Schemas["OverviewStats"];
export type Starter = Schemas["Starter"];
export type WorkflowExport = Schemas["WorkflowExport"];

/** A Workflow made from a Starter, plus the other Workflows created with it. */
export type StarterWorkflow = Workflow & {
  also_created: { id: string; name: string }[];
};

/** A published Version with its graph (the detail route is untyped on the server). */
export interface WorkflowVersionDetail extends WorkflowVersion {
  graph: Draft;
  output_expression: string | null;
}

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

/** One page of the published Versions, newest first (ticket 55's version history). */
export const listVersions = (id: string, cursor?: string | null) =>
  unwrap<Page<WorkflowVersion>>(
    api.GET("/api/v1/workflows/{workflow_id}/versions", {
      params: {
        path: { workflow_id: id },
        query: { cursor: cursor ?? null, limit: 50 },
      },
    }),
  );

/** Re-points the Workflow at an older published Version. No Version is created. Returns the Workflow. */
export const rollbackWorkflow = (id: string, versionId: string) =>
  unwrap<Workflow>(
    api.POST("/api/v1/workflows/{workflow_id}/rollback", {
      params: { path: { workflow_id: id } },
      body: { version_id: versionId },
    }),
  );

/** The Body Workflows a publish would move to a newer version (ticket 55). */
export const listBodyUpdates = (id: string) =>
  unwrap<BodyUpdate[]>(
    api.GET("/api/v1/workflows/{workflow_id}/body-updates", {
      params: { path: { workflow_id: id } },
    }),
  );

/** Renames a Workflow. The route is the same PATCH that saves the Draft. */
export const renameWorkflow = (id: string, name: string) =>
  unwrap<Workflow>(
    api.PATCH("/api/v1/workflows/{workflow_id}", {
      params: { path: { workflow_id: id } },
      body: { name },
    }),
  );

/** The dashboard's view of Workflows: one page of the list plus the stats strip (ticket 07). */
export const listOverview = (
  params: { q?: string; cursor?: string | null; limit?: number } = {},
) =>
  unwrap<WorkflowOverview>(
    api.GET("/api/v1/workflows/overview", {
      params: {
        query: {
          q: params.q ? params.q : null,
          cursor: params.cursor ?? null,
          limit: params.limit ?? 50,
        },
      },
    }),
  );

/** The exported document: the Draft and settings, never Credentials, Triggers or tokens. */
export const exportWorkflow = (id: string) =>
  unwrap<WorkflowExport>(
    api.GET("/api/v1/workflows/{workflow_id}/export", {
      params: { path: { workflow_id: id } },
    }),
  );

/**
 * Creates a Workflow from an exported document. A 422 carries `errors` (unknown format version,
 * a Credential or Body Workflow that is missing here).
 */
export const importWorkflow = (document: Record<string, unknown>) =>
  unwrap<Workflow>(api.POST("/api/v1/workflows/import", { body: document }));

/** Copies a Workflow. Without a name the server calls the copy "<name> (copy)". */
export const duplicateWorkflow = (id: string, name: string) =>
  unwrap<Workflow>(
    api.POST("/api/v1/workflows/{workflow_id}/duplicate", {
      params: { path: { workflow_id: id } },
      body: { name },
    }),
  );

/** The Starter workflows gallery (the same list on every visit). */
export const listStarters = () =>
  unwrap<Starter[]>(api.GET("/api/v1/starters"));

/** Creates the Workflow of one Starter. `also_created` lists the other Workflows made for it. */
export const createFromStarter = (key: string) =>
  unwrap<StarterWorkflow>(
    api.POST("/api/v1/starters/{key}/workflows", {
      params: { path: { key } },
    }),
  );

/** One published Version with its full graph (read-only view on the Versions page). */
export const getVersion = (workflowId: string, versionId: string) =>
  unwrap<WorkflowVersionDetail>(
    api.GET("/api/v1/workflows/{workflow_id}/versions/{version_id}", {
      params: {
        path: { workflow_id: workflowId, version_id: versionId },
      },
    }),
  );
