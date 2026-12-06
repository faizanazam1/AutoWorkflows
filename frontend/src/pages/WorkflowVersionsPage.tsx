import { Link, useParams } from "react-router";
import { toApiError } from "../api/client";
import {
  useAccountQuery,
  useRollbackMutation,
  useVersionsQuery,
  useWorkflowQuery,
} from "../api/queries";
import type { WorkflowVersion } from "../api/types";
import { timeText } from "./runFormat";

function authorText(version: WorkflowVersion): string {
  if (version.created_by_email !== null) return version.created_by_email;
  return version.created_by === null ? "Unknown author" : "Guest";
}

/**
 * The published Versions of one Workflow (/workflows/:id/versions), newest first. Editors and
 * owners can roll back to an older one: the server re-points the active Version at it.
 */
export function WorkflowVersionsPage() {
  const { id = "" } = useParams();
  const workflow = useWorkflowQuery(id);
  const account = useAccountQuery();
  const versions = useVersionsQuery(id);
  const rollback = useRollbackMutation(id);

  const role = account.data?.role;
  const canRollBack = role === "owner" || role === "editor";
  const items = versions.data?.pages.flatMap((page) => page.items) ?? [];
  // Whichever request failed most recently.
  const failure = [workflow.error, versions.error, rollback.error].find(
    (error) => error !== null,
  );
  const name = workflow.data?.name ?? "this workflow";

  function rollBackTo(version: WorkflowVersion) {
    const confirmed = window.confirm(
      `Roll back "${name}" to version ${version.version_no}? It becomes the active version, and Triggers and new Runs will use it.`,
    );
    if (confirmed) rollback.mutate(version.id);
  }

  return (
    <section>
      <p>
        <Link to={`/workflows/${id}/edit`}>Back to the editor</Link>
      </p>
      <h1>Version history</h1>
      {workflow.data && <p>{workflow.data.name}</p>}

      {failure && <p role="alert">{toApiError(failure).title}</p>}

      {versions.isSuccess && items.length === 0 && (
        <p>This workflow has no published versions yet.</p>
      )}

      {items.length > 0 && (
        <ul className="version-list">
          {items.map((version) => (
            <li key={version.id}>
              <strong>Version {version.version_no}</strong>{" "}
              {version.is_active && (
                <span className="workflow-status">Active</span>
              )}
              <div>
                Published {timeText(version.created_at)} by{" "}
                {authorText(version)}
              </div>
              {canRollBack && !version.is_active && (
                <button
                  type="button"
                  disabled={rollback.isPending}
                  onClick={() => rollBackTo(version)}
                >
                  Roll back to this version
                </button>
              )}
            </li>
          ))}
        </ul>
      )}

      {versions.hasNextPage && (
        <button
          type="button"
          onClick={() => void versions.fetchNextPage()}
          disabled={versions.isFetchingNextPage}
        >
          Load more
        </button>
      )}
    </section>
  );
}
