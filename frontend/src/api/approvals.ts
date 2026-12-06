// Approvals (ticket 50): the pending list and the decision. The routes are in
// api/routes/approvals.py. Their responses are plain dicts on the backend, so they are typed here.
import { api, unwrap } from "./client";
import type { ApprovalDecisionResult, ApprovalItem, Page } from "./types";

/** The approvals a person can decide, newest first. Any member may read them. */
export const listPendingApprovals = (cursor?: string | null) =>
  unwrap<Page<ApprovalItem>>(
    api.GET("/api/v1/approvals", {
      params: {
        query: { status: "pending", cursor: cursor ?? null, limit: 50 },
      },
    }),
  );

/** Approves or rejects one pending approval. The comment is optional. */
export const decideApproval = (
  approvalId: string,
  decision: "approve" | "reject",
  comment: string | null,
) =>
  unwrap<ApprovalDecisionResult>(
    api.POST("/api/v1/approvals/{approval_id}/decision", {
      params: { path: { approval_id: approvalId } },
      body: { decision, comment },
    }),
  );
