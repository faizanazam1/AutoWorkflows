/**
 * The Runs tab: this Workflow's Runs, newest first. Choosing one plays it back on the canvas, on
 * the Version it was pinned to.
 */
import { History } from "lucide-react";
import { useState } from "react";
import { toApiError } from "../../api/client";
import { useWorkflowRunsQuery } from "../../api/queries/runs";
import { StatusBadge } from "../../components/StatusBadge";
import { Button } from "../../components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "../../components/ui/popover";
import { durationText, timeText } from "../../pages/runFormat";
import { useEditor, useEditorState } from "../store/EditorProvider";

export function RunsTab() {
  const { store, workflowId } = useEditor();
  const [open, setOpen] = useState(false);
  const shown = useEditorState((state) => state.overlay?.runId ?? null);
  const runs = useWorkflowRunsQuery(workflowId, open);
  const items = runs.data?.pages.flatMap((page) => page.items) ?? [];

  function play(runId: string) {
    store.setOverlay({ runId, nodes: {}, edges: {} });
    setOpen(false);
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm">
          <History /> Runs
        </Button>
      </PopoverTrigger>
      <PopoverContent align="center" className="w-96 p-0">
        <div className="border-b border-border px-3 py-2 text-sm font-medium">
          Runs of this workflow
        </div>
        <div className="max-h-80 overflow-y-auto">
          {runs.error && (
            <p role="alert" className="p-3 text-sm text-danger">
              {toApiError(runs.error).title}
            </p>
          )}
          {runs.isPending && (
            <p className="p-3 text-sm text-muted-foreground">Loading runs…</p>
          )}
          {runs.isSuccess && items.length === 0 && (
            <p className="p-3 text-sm text-muted-foreground">
              No runs yet. Test the workflow to make one.
            </p>
          )}
          <ul aria-label="Workflow runs">
            {items.map((run) => (
              <li key={run.id}>
                <button
                  type="button"
                  aria-current={shown === run.id ? "true" : undefined}
                  onClick={() => play(run.id)}
                  className="flex w-full items-center gap-3 border-b border-border px-3 py-2 text-left text-sm last:border-b-0 hover:bg-accent aria-[current=true]:bg-accent"
                >
                  <StatusBadge status={run.status} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate">
                      {run.trigger_kind} ·{" "}
                      {timeText(run.started_at ?? run.created_at)}
                    </span>
                    <span className="block text-xs text-muted-foreground">
                      {durationText(run)}
                    </span>
                  </span>
                  <span className="font-mono text-xs text-muted-foreground">
                    {run.id.slice(0, 8)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {runs.hasNextPage && (
            <div className="p-2">
              <Button
                variant="ghost"
                size="sm"
                className="w-full"
                disabled={runs.isFetchingNextPage}
                onClick={() => void runs.fetchNextPage()}
              >
                Load more
              </Button>
            </div>
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}
