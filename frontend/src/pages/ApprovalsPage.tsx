import { ShieldCheck } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { toApiError } from "../api/client";
import {
  useApprovalsQuery,
  useDecideApprovalMutation,
} from "../api/queries/approvals";
import type { ApprovalItem, ApprovalStatus } from "../api/types";
import {
  DataTable,
  ErrorNote,
  LoadingNote,
  Page,
  PageHeader,
} from "../components/page";
import { StatusBadge } from "../components/StatusBadge";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";
import { Label, Textarea } from "../components/ui/input";
import { timeText } from "./runFormat";

/**
 * The pending approvals: Steps that wait for a person to approve or reject them. There are no
 * roles on a local install, so everyone who opens the app can decide.
 */
const VIEWS: { status: ApprovalStatus; label: string }[] = [
  { status: "pending", label: "Pending" },
  { status: "approved", label: "Approved" },
  { status: "rejected", label: "Rejected" },
  { status: "timed_out", label: "Timed out" },
];

export function ApprovalsPage() {
  const [status, setStatus] = useState<ApprovalStatus>("pending");
  const approvals = useApprovalsQuery(status);
  const items = approvals.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <Page>
      <PageHeader
        title="Approvals"
        description="Steps that wait for a person to approve or reject them."
      />

      <fieldset className="mb-5 inline-flex min-w-0 rounded-lg border border-border bg-card p-0.5">
        <legend className="sr-only">Approval status</legend>
        {VIEWS.map((view) => (
          <button
            key={view.status}
            type="button"
            aria-pressed={status === view.status}
            onClick={() => setStatus(view.status)}
            className="rounded-md px-3 py-1 text-sm font-medium text-muted-foreground transition-colors hover:text-foreground aria-pressed:bg-accent aria-pressed:text-foreground"
          >
            {view.label}
          </button>
        ))}
      </fieldset>

      {approvals.error && (
        <ErrorNote>{toApiError(approvals.error).title}</ErrorNote>
      )}
      {approvals.isPending && <LoadingNote>Loading approvals…</LoadingNote>}

      {approvals.isSuccess && items.length === 0 && (
        <EmptyState
          icon={ShieldCheck}
          title={
            status === "pending"
              ? "No approvals are waiting for a decision."
              : "No approvals here yet."
          }
        />
      )}

      {items.length > 0 && (
        <DataTable>
          <thead>
            <tr>
              <th scope="col">Workflow</th>
              <th scope="col">Step</th>
              <th scope="col">Message</th>
              <th scope="col">Requested</th>
              <th scope="col">Run</th>
              <th scope="col">
                {status === "pending" ? "Decision" : "Outcome"}
              </th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <ApprovalRow key={item.id} item={item} />
            ))}
          </tbody>
        </DataTable>
      )}

      {approvals.hasNextPage && (
        <Button
          variant="outline"
          className="mt-4"
          onClick={() => void approvals.fetchNextPage()}
          disabled={approvals.isFetchingNextPage}
        >
          Load more
        </Button>
      )}
    </Page>
  );
}

function ApprovalRow({ item }: { item: ApprovalItem }) {
  const [comment, setComment] = useState("");
  const decide = useDecideApprovalMutation();
  const failure = decide.error ? toApiError(decide.error) : null;
  const commentId = `comment-${item.id}`;
  const decided = item.status !== "pending";

  function send(decision: "approve" | "reject") {
    const text = comment.trim();
    decide.mutate({
      approvalId: item.id,
      decision,
      comment: text === "" ? null : text,
    });
  }

  return (
    <tr>
      <td className="font-medium">{item.workflow_name}</td>
      <td>{item.node_key}</td>
      <td>
        {item.message ?? (
          <span className="text-muted-foreground">No message</span>
        )}
      </td>
      <td>{timeText(item.created_at)}</td>
      <td>
        <Link
          to={`/runs/${item.run_id}`}
          className="text-brand hover:underline"
        >
          View run
        </Link>
      </td>
      <td className="w-72">
        {decided ? (
          <div className="flex flex-col gap-1 text-sm">
            <span>
              <StatusBadge status={item.status} />
            </span>
            {item.comment && <span>{item.comment}</span>}
            <span className="text-xs text-muted-foreground">
              {item.decided_at ? `Decided ${timeText(item.decided_at)}` : ""}
            </span>
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            <Label htmlFor={commentId}>Comment</Label>
            <Textarea
              id={commentId}
              value={comment}
              rows={2}
              maxLength={2000}
              onChange={(event) => setComment(event.target.value)}
            />
            <div className="flex gap-2">
              <Button
                size="sm"
                onClick={() => send("approve")}
                disabled={decide.isPending}
              >
                Approve
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() => send("reject")}
                disabled={decide.isPending}
              >
                Reject
              </Button>
            </div>
            {failure && (
              <p role="alert" className="text-xs text-danger">
                {failure.detail ?? failure.title}
              </p>
            )}
          </div>
        )}
      </td>
    </tr>
  );
}
