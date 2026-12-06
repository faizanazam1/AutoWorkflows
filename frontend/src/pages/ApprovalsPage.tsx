import { useState } from "react";
import { Link } from "react-router";
import { toApiError } from "../api/client";
import {
  useAccountQuery,
  useApprovalsQuery,
  useDecideApprovalMutation,
} from "../api/queries";
import type { ApprovalItem } from "../api/types";
import { timeText } from "./runFormat";

/**
 * The pending approvals: Steps that wait for a person to approve or reject them (ticket 50). Every
 * member reads the list. Only editors and owners get the decision buttons, which the server checks
 * too.
 */
export function ApprovalsPage() {
  const account = useAccountQuery();
  const approvals = useApprovalsQuery();
  const items = approvals.data?.pages.flatMap((page) => page.items) ?? [];
  const role = account.data?.role;
  const canDecide = role === "owner" || role === "editor";

  return (
    <section>
      <h1>Approvals</h1>
      <p>Steps that wait for a person to approve or reject them.</p>

      {approvals.error && (
        <p role="alert">{toApiError(approvals.error).title}</p>
      )}

      {approvals.isSuccess && items.length === 0 && (
        <p>No approvals are waiting for a decision.</p>
      )}

      {items.length > 0 && (
        <table className="run-table">
          <thead>
            <tr>
              <th scope="col">Workflow</th>
              <th scope="col">Step</th>
              <th scope="col">Message</th>
              <th scope="col">Requested</th>
              <th scope="col">Run</th>
              {canDecide && <th scope="col">Decision</th>}
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <ApprovalRow key={item.id} item={item} canDecide={canDecide} />
            ))}
          </tbody>
        </table>
      )}

      {approvals.hasNextPage && (
        <button
          type="button"
          className="secondary"
          onClick={() => void approvals.fetchNextPage()}
          disabled={approvals.isFetchingNextPage}
        >
          Load more
        </button>
      )}
    </section>
  );
}

function ApprovalRow({
  item,
  canDecide,
}: {
  item: ApprovalItem;
  canDecide: boolean;
}) {
  const [comment, setComment] = useState("");
  const decide = useDecideApprovalMutation();
  const failure = decide.error ? toApiError(decide.error) : null;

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
      <td>{item.workflow_name}</td>
      <td>{item.node_key}</td>
      <td>{item.message ?? <span className="muted">No message</span>}</td>
      <td>{timeText(item.created_at)}</td>
      <td>
        <Link to={`/runs/${item.run_id}`}>View run</Link>
      </td>
      {canDecide && (
        <td>
          <label>
            Comment
            <textarea
              value={comment}
              maxLength={2000}
              onChange={(event) => setComment(event.target.value)}
            />
          </label>
          <div>
            <button
              type="button"
              onClick={() => send("approve")}
              disabled={decide.isPending}
            >
              Approve
            </button>{" "}
            <button
              type="button"
              className="secondary"
              onClick={() => send("reject")}
              disabled={decide.isPending}
            >
              Reject
            </button>
          </div>
          {failure && <p role="alert">{failure.detail ?? failure.title}</p>}
        </td>
      )}
    </tr>
  );
}
