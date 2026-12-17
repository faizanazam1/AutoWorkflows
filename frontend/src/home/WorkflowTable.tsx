import {
  ArrowDown,
  ArrowUp,
  ArrowUpDown,
  Search,
  Workflow as WorkflowIcon,
} from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { toApiError } from "../api/client";
import {
  useArchiveWorkflow,
  useDuplicateWorkflow,
  useExportWorkflow,
  useOverviewQuery,
  useToggleWorkflow,
} from "../api/queries/workflows";
import type { WorkflowOverviewItem } from "../api/workflows";
import { DataTable, ErrorNote, LoadingNote } from "../components/page";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";
import { Input } from "../components/ui/input";
import { cn } from "../lib/cn";
import { ConfirmDialog } from "./ConfirmDialog";
import { downloadJson } from "./download";
import { hasRunInFlight } from "./format";
import { copyName, exportFileName } from "./names";
import { nextSort, type SortKey, type SortState, sortRows } from "./sort";
import { WorkflowRow } from "./WorkflowRow";

/**
 * The searchable, sortable table of Workflows with cursor paging. Search runs on the server
 * (name contains); sorting orders the rows loaded so far.
 */
export function WorkflowTable() {
  const navigate = useNavigate();
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<SortState | null>(null);
  const q = search.trim();
  const overview = useOverviewQuery(q);
  const toggle = useToggleWorkflow();
  const archive = useArchiveWorkflow();
  const duplicate = useDuplicateWorkflow();
  const exporter = useExportWorkflow();
  const [disabling, setDisabling] = useState<WorkflowOverviewItem | null>(null);
  const [archiving, setArchiving] = useState<WorkflowOverviewItem | null>(null);

  const items = overview.data?.pages.flatMap((page) => page.items) ?? [];
  const rows = sortRows(items, sort);
  // Whichever request failed most recently.
  const failure = [
    overview.error,
    toggle.error,
    archive.error,
    duplicate.error,
    exporter.error,
  ].find((error) => error !== null);

  function requestToggle(item: WorkflowOverviewItem) {
    if (item.enabled && hasRunInFlight(item)) setDisabling(item);
    else toggle.mutate(item);
  }

  function exportOne(item: WorkflowOverviewItem) {
    exporter.mutate(item.id, {
      onSuccess: (document) =>
        downloadJson(exportFileName(item.name), document),
    });
  }

  function duplicateOne(item: WorkflowOverviewItem) {
    duplicate.mutate(
      { id: item.id, name: copyName(item.name) },
      { onSuccess: (copy) => navigate(`/workflows/${copy.id}/edit`) },
    );
  }

  return (
    <div className="flex flex-col gap-3">
      <div className="relative w-72">
        <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input
          type="search"
          aria-label="Search workflows"
          placeholder="Search workflows"
          className="pl-8"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          maxLength={100}
        />
      </div>

      {failure && <ErrorNote>{toApiError(failure).title}</ErrorNote>}
      {overview.isPending && <LoadingNote>Loading workflows…</LoadingNote>}
      {overview.isError && (
        <Button
          variant="outline"
          size="sm"
          className="self-start"
          onClick={() => void overview.refetch()}
        >
          Try again
        </Button>
      )}

      {overview.isSuccess && rows.length === 0 && (
        <EmptyState
          icon={WorkflowIcon}
          title={q ? `No workflows match “${q}”.` : "No workflows yet."}
        />
      )}

      {rows.length > 0 && (
        <DataTable>
          <thead>
            <tr>
              <SortableHeader
                label="Name"
                sortKey="name"
                sort={sort}
                onSort={setSort}
              />
              <th scope="col">Enabled</th>
              <th scope="col">Triggers</th>
              <SortableHeader
                label="Last run"
                sortKey="last_run"
                sort={sort}
                onSort={setSort}
              />
              <SortableHeader
                label="7-day success"
                sortKey="success"
                sort={sort}
                onSort={setSort}
              />
              <th scope="col">
                <span className="sr-only">Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((item) => (
              <WorkflowRow
                key={item.id}
                item={item}
                onToggle={() => requestToggle(item)}
                onDuplicate={() => duplicateOne(item)}
                onExport={() => exportOne(item)}
                onArchive={() => setArchiving(item)}
              />
            ))}
          </tbody>
        </DataTable>
      )}

      {overview.hasNextPage && (
        <Button
          variant="outline"
          className="self-start"
          onClick={() => void overview.fetchNextPage()}
          disabled={overview.isFetchingNextPage}
        >
          Load more
        </Button>
      )}

      <ConfirmDialog
        open={disabling !== null}
        onOpenChange={(open) => !open && setDisabling(null)}
        title={`Disable “${disabling?.name ?? ""}”?`}
        description="A Run of this Workflow is still going. Disabling it stops new Runs from its Triggers; the Run that is going carries on."
        confirmLabel="Disable"
        onConfirm={() => {
          if (disabling) toggle.mutate(disabling);
          setDisabling(null);
        }}
      />

      <ConfirmDialog
        open={archiving !== null}
        onOpenChange={(open) => !open && setArchiving(null)}
        title={`Archive “${archiving?.name ?? ""}”?`}
        description="It will be disabled and hidden from this list. Its Runs and history are kept."
        confirmLabel="Archive"
        destructive
        pending={archive.isPending}
        onConfirm={() => {
          if (archiving) {
            archive.mutate(archiving, { onSettled: () => setArchiving(null) });
          }
        }}
      />
    </div>
  );
}

function SortableHeader({
  label,
  sortKey,
  sort,
  onSort,
}: {
  label: string;
  sortKey: SortKey;
  sort: SortState | null;
  onSort: (next: SortState | null) => void;
}) {
  const active = sort?.key === sortKey ? sort : null;
  const Icon =
    active === null
      ? ArrowUpDown
      : active.direction === "ascending"
        ? ArrowUp
        : ArrowDown;
  return (
    <th
      scope="col"
      aria-sort={
        active === null
          ? "none"
          : active.direction === "ascending"
            ? "ascending"
            : "descending"
      }
    >
      <button
        type="button"
        onClick={() => onSort(nextSort(sort, sortKey))}
        className={cn(
          "inline-flex items-center gap-1 rounded-sm hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none",
          active !== null && "text-foreground",
        )}
      >
        {label}
        <Icon className="size-3" />
      </button>
    </th>
  );
}
