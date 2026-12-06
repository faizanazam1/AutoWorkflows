// Aliases over the schema generated from the backend (schema.d.ts, regenerate with
// `npm run gen:api`). Shapes the backend does not declare (the Workflow routes return a plain
// dict) are typed by hand here, and say so.
import type { ValidationIssue } from "./client";
import type { components } from "./schema";

type Schemas = components["schemas"];

export type Account = Schemas["AccountOut"];
export type Role = Account["role"];
export type AccountUser = Account["user"];
export type AccountWorkspace = Account["workspace"];
export type ResetRequestResult = Schemas["ResetRequestOut"];
/** One registered Node type, from GET /node-types. */
export type NodeTypeInfo = Schemas["NodeTypeOut"];
/** A Body Workflow whose active version is not the one pinned here, from GET /body-updates. */
export type BodyUpdate = Schemas["BodyUpdate"];

/**
 * A Draft's Node, as stored in the graph JSON (domain/graph.py NodeSpec). `ui` is the editor's
 * own place for the canvas position; the backend stores it without reading it.
 */
export interface DraftNode {
  key: string;
  type: string;
  type_version: number;
  name?: string;
  config: Record<string, unknown>;
  retry?: {
    max_attempts: number;
    base_delay_s: number;
    max_delay_s: number;
  } | null;
  timeout_s?: number | null;
  trigger_rule?: string;
  ui?: { x: number; y: number; [extra: string]: unknown } | null;
}

/** A Draft's Edge. `from` is a Node key; `port` is one of the source Node's ports, or "error". */
export interface DraftEdge {
  id: string;
  from: string;
  port: string;
  to: string;
}

/** The graph JSON of a Draft (domain/graph.py Graph). Hand-written: the Workflow routes return a dict. */
export interface Draft {
  schema_version: 1;
  nodes: DraftNode[];
  edges: DraftEdge[];
}

/** Not in the schema yet: GET /workflows and friends return an untyped dict. Keep in step with api/routes/workflows.py and workflow_versions.py. */
export interface Workflow {
  id: string;
  name: string;
  draft: Draft;
  /**
   * The Draft's validation errors (empty when valid). The server returns them from GET, POST and
   * PATCH. The list endpoint leaves them out, so they are optional here.
   */
  draft_issues?: ValidationIssue[];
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

/** A Run's status. Test Runs have `trigger_kind: "test"`. */
export type RunStatus = Run["status"];

/**
 * A Run, as the run routes return it (api/routes/runs.py `_RUN_COLUMNS`). Test Runs have
 * `trigger_kind: "test"`. Hand-written: the run routes return a dict.
 */
export interface Run {
  id: string;
  workflow_id: string;
  workflow_version_id: string;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  failure_reason: string | null;
  trigger_kind: string;
  trigger_payload: Record<string, unknown>;
  lineage_id: string;
  /** The Run this one replays, when `trigger_kind` is "replay". */
  replay_of_run_id: string | null;
  /** The Run this one re-runs, when `trigger_kind` is "rerun". */
  rerun_of_run_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  pending_steps: number;
}

/** A row of GET /runs: a Run with the name of its Workflow. */
export interface RunListItem extends Run {
  workflow_name: string;
}

/** One Step of a Run (api/routes/runs.py `_STEP_COLUMNS`). Input and output are already scrubbed. */
export interface RunStep {
  id: string;
  node_key: string;
  node_type: string;
  status: string;
  attempt: number;
  input: unknown;
  output: unknown;
  error: unknown;
  emitted_port: string | null;
  handled: boolean;
  started_at: string | null;
  finished_at: string | null;
}

/** One Attempt of a Step (api/routes/runs.py `_ATTEMPT_COLUMNS`). */
export interface StepAttempt {
  attempt_no: number;
  started_at: string | null;
  finished_at: string | null;
  outcome: string | null;
  error_class: string | null;
  message: string | null;
}

/**
 * One entry of a Run's timeline, as the SSE stream and GET /runs/{id}/events send it. `seq` is
 * the cursor. `data` holds the kind's payload: `{status}` for run_status and step_status, and the
 * log fields for log.
 */
export interface RunEvent {
  seq: number;
  kind: "run_status" | "step_status" | "log";
  step_id: string | null;
  node_key: string | null;
  attempt: number | null;
  data: Record<string, unknown>;
  created_at: string;
}

/** One item of the Dead-letter queue (api/routes/dead_letter.py). */
export interface DeadLetterItem {
  step_id: string;
  run_id: string;
  workflow_id: string;
  workflow_name: string;
  node_key: string;
  node_type: string;
  error: unknown;
  attempt: number;
  failed_at: string | null;
  run_created_at: string;
}

export type ApprovalStatus = "pending" | "approved" | "rejected" | "timed_out";

/** One approval in the list (api/routes/approvals.py). `message` is the rendered text, or null. */
export interface ApprovalItem {
  id: string;
  run_id: string;
  step_id: string;
  node_key: string;
  workflow_id: string;
  workflow_name: string;
  message: string | null;
  status: ApprovalStatus;
  comment: string | null;
  decided_by: string | null;
  decided_at: string | null;
  created_at: string;
}

/** What the decision endpoint answers (api/routes/approvals.py). */
export interface ApprovalDecisionResult {
  decision: "approved" | "rejected";
  comment: string | null;
  decided_by: string | null;
  decided_at: string;
}

/**
 * A published Workflow Version, as the versions list returns it (api/routes/workflow_versions.py).
 * `created_by_email` is null for a guest and for a user who no longer exists.
 */
export interface WorkflowVersion {
  id: string;
  workflow_id: string;
  version_no: number;
  kind: "published";
  content_hash: string;
  created_at: string;
  created_by: string | null;
  created_by_email: string | null;
  is_active: boolean;
}
