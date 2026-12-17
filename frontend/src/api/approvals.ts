// Approvals (ticket 50): the pending list and the decision. The routes are in
// api/routes/approvals.py. Their responses are plain dicts on the backend, so they are typed here.
import { api, unwrap } from "./client";
import type {
  ApprovalDecisionResult,
  ApprovalItem,
  ApprovalStatus,
  Page,
} from "./types";

/** The approvals with one status, newest first. Pending ones are the ones a person can decide. */
export const listApprovals = (status: ApprovalStatus, cursor?: string | null) =>
  unwrap<Page<ApprovalItem>>(
    api.GET("/api/v1/approvals", {
      params: { query: { status, cursor: cursor ?? null, limit: 50 } },
    }),
  );

/** The approvals a person can decide, newest first. */
export const listPendingApprovals = (cursor?: string | null) =>
  listApprovals("pending", cursor);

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
