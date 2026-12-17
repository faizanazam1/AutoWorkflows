import { api, unwrap } from "./client";

/** GET /workspace. The one local Workspace is never shown; only its settings are. */
export interface WorkspaceInfo {
  id: string;
  name: string;
  settings: { error_workflow_id: string | null; [key: string]: unknown };
}

/** GET /system: what the About box shows. */
export interface SystemInfo {
  version: string;
  role: string;
  health: { status: "ok" | "error"; app: "ok"; database: "ok" | "error" };
}

export const getWorkspace = () =>
  unwrap<WorkspaceInfo>(api.GET("/api/v1/workspace"));

/** Sets or clears (null) the Error workflow. 422 `error_workflow_invalid` when it is not published. */
export const setErrorWorkflow = (workflowId: string | null) =>
  unwrap<WorkspaceInfo>(
    api.PATCH("/api/v1/workspace", {
      body: { settings: { error_workflow_id: workflowId } },
    }),
  );

export const getSystem = () => unwrap<SystemInfo>(api.GET("/api/v1/system"));
