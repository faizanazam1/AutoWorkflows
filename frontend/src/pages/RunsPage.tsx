import { Play } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { toApiError } from "../api/client";
import { useRunHistoryQuery } from "../api/queries/runs";
import { useWorkflowsQuery } from "../api/queries/workflows";
import type { RunFilters } from "../api/runs";
import type { RunStatus } from "../api/types";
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
import { Label } from "../components/ui/input";
import { NativeSelect } from "../components/ui/native-select";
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
    <Page>
      <PageHeader title="Runs" description="Every run of every workflow." />

      <form
        className="mb-5 flex items-end gap-3"
        aria-label="Run filters"
        onSubmit={(event) => event.preventDefault()}
      >
        <div className="flex w-44 flex-col gap-1.5">
          <Label htmlFor="run-status">Status</Label>
          <NativeSelect
            id="run-status"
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
          </NativeSelect>
        </div>
        <div className="flex w-56 flex-col gap-1.5">
          <Label htmlFor="run-workflow">Workflow</Label>
          <NativeSelect
            id="run-workflow"
            value={workflowId}
            onChange={(event) => setWorkflowId(event.target.value)}
          >
            <option value="">All workflows</option>
            {workflowItems.map((workflow) => (
              <option key={workflow.id} value={workflow.id}>
                {workflow.name}
              </option>
            ))}
          </NativeSelect>
        </div>
      </form>

      {runs.error && <ErrorNote>{toApiError(runs.error).title}</ErrorNote>}
      {runs.isPending && <LoadingNote>Loading runs…</LoadingNote>}

      {runs.isSuccess && items.length === 0 && (
        <EmptyState icon={Play} title="No runs match these filters." />
      )}

      {items.length > 0 && (
        <DataTable>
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
                    className="font-medium hover:underline"
                  >
                    {run.workflow_name}
                  </Link>
                </td>
                <td>
                  <StatusBadge status={run.status} />
                </td>
                <td>{run.trigger_kind}</td>
                <td>{timeText(run.started_at ?? run.created_at)}</td>
                <td>{durationText(run)}</td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}

      {runs.hasNextPage && (
        <Button
          variant="outline"
          className="mt-4"
          onClick={() => void runs.fetchNextPage()}
          disabled={runs.isFetchingNextPage}
        >
          Load more
        </Button>
      )}
    </Page>
  );
}
