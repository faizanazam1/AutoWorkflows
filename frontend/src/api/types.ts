// Aliases over the schema generated from the backend (schema.d.ts, regenerate with
// `npm run gen:api`). Shapes the backend does not declare (the Workflow routes return a plain
// dict) are typed by hand here, and say so.
import type { components } from "./schema";

type Schemas = components["schemas"];

export type Account = Schemas["AccountOut"];
export type Role = Account["role"];
export type AccountUser = Account["user"];
export type AccountWorkspace = Account["workspace"];
export type ResetRequestResult = Schemas["ResetRequestOut"];

/** Not in the schema yet: GET /workflows and friends return an untyped dict. Keep in step with api/routes/workflows.py and workflow_versions.py. */
export interface Workflow {
  id: string;
  name: string;
  draft: unknown;
  enabled: boolean;
  archived_at: string | null;
  active_version_id: string | null;
  max_concurrent_runs: number | null;
  on_limit: "queue" | "drop";
  run_timeout_s: number | null;
  created_at: string;
  updated_at: string;
}

/** The cursor-page envelope used by list routes (api/pagination.py). */
export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}
