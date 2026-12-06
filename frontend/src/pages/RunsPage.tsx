import { useState } from "react";
import { Link } from "react-router";
import { toApiError } from "../api/client";
import { useRunHistoryQuery, useWorkflowsQuery } from "../api/queries";
import type { RunFilters } from "../api/runs";
import type { RunStatus } from "../api/types";
import { durationText, timeText } from "./runFormat";

const STATUSES: RunStatus[] = [
  "queued",
  "running",
  "succeeded",
  "failed",
  "cancelled",
];

/** Every Run in the Workspace, newest first. Filters by status and by Workflow. */
export function RunsPage() {
  const [status, setStatus] = useState<RunStatus | "">("");
  const [workflowId, setWorkflowId] = useState("");
  const filters: RunFilters = {
    status: status === "" ? null : status,
    workflowId: workflowId === "" ? null : workflowId,
  };
  const runs = useRunHistoryQuery(filters);
  const workflows = useWorkflowsQuery();

  const items = runs.data?.pages.flatMap((page) => page.items) ?? [];
  const workflowItems =
    workflows.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <section>
      <h1>Runs</h1>

      <form className="inline-form" aria-label="Run filters">
        <label>
          Status
          <select
            value={status}
            onChange={(event) =>
              setStatus(event.target.value as RunStatus | "")
            }
          >
            <option value="">All statuses</option>
            {STATUSES.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </select>
        </label>
        <label>
          Workflow
          <select
            value={workflowId}
            onChange={(event) => setWorkflowId(event.target.value)}
          >
            <option value="">All workflows</option>
            {workflowItems.map((workflow) => (
              <option key={workflow.id} value={workflow.id}>
                {workflow.name}
              </option>
            ))}
          </select>
        </label>
      </form>

      {runs.error && <p role="alert">{toApiError(runs.error).title}</p>}

      {runs.isSuccess && items.length === 0 && (
        <p>No runs match these filters.</p>
      )}

      {items.length > 0 && (
        <table className="run-table">
          <thead>
            <tr>
              <th scope="col">Workflow</th>
              <th scope="col">Status</th>
              <th scope="col">Trigger</th>
              <th scope="col">Started</th>
              <th scope="col">Duration</th>
            </tr>
          </thead>
          <tbody>
            {items.map((run) => (
              <tr key={run.id}>
                <td>
                  <Link
                    to={`/runs/${run.id}`}
                    aria-label={`Open run of ${run.workflow_name}`}
                  >
                    {run.workflow_name}
                  </Link>
                </td>
                <td>{run.status}</td>
                <td>{run.trigger_kind}</td>
                <td>{timeText(run.started_at ?? run.created_at)}</td>
                <td>{durationText(run)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {runs.hasNextPage && (
        <button
          type="button"
          className="secondary"
          onClick={() => void runs.fetchNextPage()}
          disabled={runs.isFetchingNextPage}
        >
          Load more
        </button>
      )}
    </section>
  );
}
