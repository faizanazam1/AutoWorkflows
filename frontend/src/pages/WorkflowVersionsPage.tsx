import { ArrowLeft, ChevronDown, ChevronRight, RotateCcw } from "lucide-react";
import { useState } from "react";
import { Link, useParams } from "react-router";
import { toApiError } from "../api/client";
import {
  useRollbackMutation,
  useVersionDetailQuery,
  useVersionsQuery,
  useWorkflowQuery,
} from "../api/queries/workflows";
import type { WorkflowVersion } from "../api/types";
import { ErrorNote, LoadingNote, Page, PageHeader } from "../components/page";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";
import { toast } from "../components/ui/toast";
import { ConfirmDialog } from "../home/ConfirmDialog";
import { relativeTime } from "../home/format";
import { VersionGraph } from "../home/VersionGraph";
import { timeText } from "./runFormat";

/**
 * The published Versions of one Workflow (/workflows/:id/versions), newest first. Each Version can
 * show its graph read-only. Any Version but the active one can be rolled back to, after
 * confirmation: the server re-points the active Version at it.
 */
export function WorkflowVersionsPage() {
  const { id = "" } = useParams();
  const workflow = useWorkflowQuery(id);
  const versions = useVersionsQuery(id);
  const rollback = useRollbackMutation(id);
  const [open, setOpen] = useState<string | null>(null);
  const [rollingBack, setRollingBack] = useState<WorkflowVersion | null>(null);

  const items = versions.data?.pages.flatMap((page) => page.items) ?? [];
  // Whichever request failed most recently.
  const failure = [workflow.error, versions.error, rollback.error].find(
    (error) => error !== null,
  );
  const name = workflow.data?.name ?? "this workflow";

  function confirmRollback() {
    if (rollingBack === null) return;
    const target = rollingBack;
    rollback.mutate(target.id, {
      onSuccess: () => {
        toast.success(`Rolled back to version ${target.version_no}`);
        setRollingBack(null);
      },
      onError: () => setRollingBack(null),
    });
  }

  return (
    <Page className="max-w-3xl">
      <Link
        to={`/workflows/${id}/edit`}
        className="mb-4 inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4" /> Back to the editor
      </Link>
      <PageHeader title="Version history" description={workflow.data?.name} />

      {failure && <ErrorNote>{toApiError(failure).title}</ErrorNote>}
      {versions.isPending && <LoadingNote>Loading versions…</LoadingNote>}

      {versions.isSuccess && items.length === 0 && (
        <EmptyState title="This workflow has no published versions yet." />
      )}

      {items.length > 0 && (
        <ul className="flex flex-col gap-3">
          {items.map((version) => {
            const expanded = open === version.id;
            return (
              <li
                key={version.id}
                className="rounded-xl border border-border bg-card"
              >
                <div className="flex items-center gap-4 px-4 py-3">
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-expanded={expanded}
                    aria-label={`${expanded ? "Hide" : "Show"} graph of version ${version.version_no}`}
                    onClick={() => setOpen(expanded ? null : version.id)}
                  >
                    {expanded ? <ChevronDown /> : <ChevronRight />}
                  </Button>
                  <div className="flex-1">
                    <p className="flex items-center gap-2 font-medium">
                      Version {version.version_no}
                      {version.is_active && (
                        <Badge variant="success">Active</Badge>
                      )}
                    </p>
                    <p className="text-xs text-muted-foreground">
                      Published {timeText(version.created_at)} ·{" "}
                      {relativeTime(version.created_at)}
                    </p>
                  </div>
                  {!version.is_active && (
                    <Button
                      variant="outline"
                      size="sm"
                      disabled={rollback.isPending}
                      onClick={() => setRollingBack(version)}
                    >
                      <RotateCcw /> Roll back to this version
                    </Button>
                  )}
                </div>
                {expanded && (
                  <div className="border-t border-border p-4">
                    <VersionBody
                      workflowId={id}
                      versionId={version.id}
                      versionNo={version.version_no}
                    />
                  </div>
                )}
              </li>
            );
          })}
        </ul>
      )}

      {versions.hasNextPage && (
        <Button
          variant="outline"
          className="mt-4"
          onClick={() => void versions.fetchNextPage()}
          disabled={versions.isFetchingNextPage}
        >
          Load more
        </Button>
      )}

      <ConfirmDialog
        open={rollingBack !== null}
        onOpenChange={(next) => !next && setRollingBack(null)}
        title={`Roll back “${name}”?`}
        description={`Version ${rollingBack?.version_no ?? ""} becomes the active version. Triggers and new Runs will use it.`}
        confirmLabel="Roll back"
        pending={rollback.isPending}
        onConfirm={confirmRollback}
      />
    </Page>
  );
}

function VersionBody({
  workflowId,
  versionId,
  versionNo,
}: {
  workflowId: string;
  versionId: string;
  versionNo: number;
}) {
  const detail = useVersionDetailQuery(workflowId, versionId, true);
  if (detail.isPending) return <LoadingNote>Loading the graph…</LoadingNote>;
  if (detail.isError)
    return <ErrorNote>{toApiError(detail.error).title}</ErrorNote>;
  return (
    <VersionGraph
      draft={detail.data.graph}
      label={`Graph of version ${versionNo}, read only`}
    />
  );
}
