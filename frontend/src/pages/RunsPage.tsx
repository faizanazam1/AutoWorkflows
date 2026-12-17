import { Play } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { toApiError } from "../api/client";
import { useRunHistoryQuery } from "../api/queries/runs";
import { useWorkflowsQuery } from "../api/queries/workflows";
import { type RunFilters, TRIGGER_KINDS } from "../api/runs";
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

/** How far back a time filter looks, in milliseconds. */
const WINDOWS: { value: string; label: string; ms: number }[] = [
  { value: "1h", label: "Last hour", ms: 3_600_000 },
  { value: "24h", label: "Last 24 hours", ms: 86_400_000 },
  { value: "7d", label: "Last 7 days", ms: 7 * 86_400_000 },
];

/** The most pages read on their own to fill a list that a client-side filter has thinned out. */
const AUTO_PAGES = 10;

/**
 * Every Run, newest first. The API narrows by status and Workflow. The trigger kind and time
 * filters (and the Child Runs of one parent, from a Loop or Sub-workflow link) are applied to the
 * pages read so far: the list is newest first, so a time filter stops paging once it passes the
 * window, and the other filters read on until a page of matches is found.
 */
export function RunsPage() {
  const [params] = useSearchParams();
  const [status, setStatus] = useState<RunStatus | "">("");
  const [workflowId, setWorkflowId] = useState(params.get("workflow") ?? "");
  const [triggerKind, setTriggerKind] = useState("");
  const [timeWindow, setTimeWindow] = useState("");
  const parent = params.get("parent");
  const filters: RunFilters = {
    status: status === "" ? null : status,
    workflowId: workflowId === "" ? null : workflowId,
  };
  const runs = useRunHistoryQuery(filters);
  const workflows = useWorkflowsQuery();

  const since = WINDOWS.find((item) => item.value === timeWindow);
  // The time filter is read once per render of the page, from the clock.
  const cutoff = since ? Date.now() - since.ms : null;
  const loaded = runs.data?.pages.flatMap((page) => page.items) ?? [];
  const items = loaded.filter(
    (run) =>
      (triggerKind === "" || run.trigger_kind === triggerKind) &&
      (parent === null || run.parent_run_id === parent) &&
      (cutoff === null || Date.parse(run.created_at) >= cutoff),
  );
  const last = loaded.at(-1);
  const pastWindow =
    cutoff !== null &&
    last !== undefined &&
    Date.parse(last.created_at) < cutoff;
  const narrowed = triggerKind !== "" || parent !== null || cutoff !== null;
  const canLoadMore = runs.hasNextPage && !pastWindow;
  const pagesLoaded = runs.data?.pages.length ?? 0;

  useEffect(() => {
    if (
      narrowed &&
      canLoadMore &&
      items.length < 20 &&
      pagesLoaded < AUTO_PAGES &&
      !runs.isFetchingNextPage
    ) {
      void runs.fetchNextPage();
    }
  }, [narrowed, canLoadMore, items.length, pagesLoaded, runs]);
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
        <div className="flex w-44 flex-col gap-1.5">
          <Label htmlFor="run-trigger">Trigger</Label>
          <NativeSelect
            id="run-trigger"
            value={triggerKind}
            onChange={(event) => setTriggerKind(event.target.value)}
          >
            <option value="">All triggers</option>
            {TRIGGER_KINDS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div className="flex w-44 flex-col gap-1.5">
          <Label htmlFor="run-window">Time</Label>
          <NativeSelect
            id="run-window"
            value={timeWindow}
            onChange={(event) => setTimeWindow(event.target.value)}
          >
            <option value="">Any time</option>
            {WINDOWS.map((item) => (
              <option key={item.value} value={item.value}>
                {item.label}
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

      {parent !== null && (
        <p className="mb-3 text-sm text-muted-foreground">
          Showing the child runs of run{" "}
          <Link to={`/runs/${parent}`} className="text-brand hover:underline">
            {parent.slice(0, 8)}
          </Link>
          .
        </p>
      )}

      {runs.isSuccess && items.length === 0 && !runs.isFetchingNextPage && (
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

      {canLoadMore && (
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
