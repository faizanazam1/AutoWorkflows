import { api, unwrap } from "./client";
import type { Page } from "./types";

/** The kinds the server stores. A manual Trigger is not stored: it is the Run button. */
export type TriggerKind = "webhook" | "cron" | "poll";

/**
 * One Trigger, as api/routes/triggers.py returns it (the routes answer with an untyped dict, so
 * this is hand-written). `url` holds the webhook token: show it only on create and rotate.
 */
export interface Trigger {
  id: string;
  workflow_id: string;
  kind: TriggerKind;
  config: Record<string, unknown>;
  /** Webhook Triggers only. The token is part of it. */
  url: string | null;
  /** Schedule Triggers: the next instant the Trigger fires. Polling: when it polls next. */
  next_fire_at: string | null;
  consecutive_failures: number;
  /** Why a polling Trigger switched itself off, or null while it is enabled. */
  disabled_reason: string | null;
  created_at: string;
  updated_at: string;
}

export const listTriggers = (workflowId: string) =>
  unwrap<Page<Trigger>>(
    api.GET("/api/v1/workflows/{workflow_id}/triggers", {
      params: { path: { workflow_id: workflowId }, query: { limit: 100 } },
    }),
  );

export const createTrigger = (
  workflowId: string,
  body: { kind: TriggerKind; config: Record<string, unknown> },
) =>
  unwrap<Trigger>(
    api.POST("/api/v1/workflows/{workflow_id}/triggers", {
      params: { path: { workflow_id: workflowId } },
      body,
    }),
  );

export const updateTrigger = (
  triggerId: string,
  config: Record<string, unknown>,
) =>
  unwrap<Trigger>(
    api.PATCH("/api/v1/triggers/{trigger_id}", {
      params: { path: { trigger_id: triggerId } },
      body: { config },
    }),
  );

export const deleteTrigger = (triggerId: string) =>
  unwrap<void>(
    api.DELETE("/api/v1/triggers/{trigger_id}", {
      params: { path: { trigger_id: triggerId } },
    }),
  );

export const rotateTrigger = (triggerId: string) =>
  unwrap<Trigger>(
    api.POST("/api/v1/triggers/{trigger_id}/rotate", {
      params: { path: { trigger_id: triggerId } },
    }),
  );

/** Starts a manual Run of the published Version. 409 `not_published` when there is none. */
export const startManualRun = (
  workflowId: string,
  payload: Record<string, unknown>,
) =>
  unwrap<{ id: string; status: string }>(
    api.POST("/api/v1/workflows/{workflow_id}/runs", {
      params: { path: { workflow_id: workflowId } },
      body: { payload },
    }),
  );
