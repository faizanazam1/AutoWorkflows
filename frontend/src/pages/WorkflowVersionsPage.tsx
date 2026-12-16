import { ArrowLeft, RotateCcw } from "lucide-react";
import { Link, useParams } from "react-router";
import { toApiError } from "../api/client";
import {
  useRollbackMutation,
  useVersionsQuery,
  useWorkflowQuery,
} from "../api/queries/workflows";
import type { WorkflowVersion } from "../api/types";
import { ErrorNote, LoadingNote, Page, PageHeader } from "../components/page";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";
import { timeText } from "./runFormat";

/**
 * The published Versions of one Workflow (/workflows/:id/versions), newest first. Any version but
 * the active one can be rolled back to: the server re-points the active Version at it.
 */
export function WorkflowVersionsPage() {
  const { id = "" } = useParams();
  const workflow = useWorkflowQuery(id);
  const versions = useVersionsQuery(id);
  const rollback = useRollbackMutation(id);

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
        <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
          {items.map((version) => (
            <li key={version.id} className="flex items-center gap-4 px-4 py-3">
              <div className="flex-1">
                <p className="flex items-center gap-2 font-medium">
                  Version {version.version_no}
                  {version.is_active && <Badge variant="success">Active</Badge>}
                </p>
                <p className="text-xs text-muted-foreground">
                  Published {timeText(version.created_at)}
                </p>
              </div>
              {!version.is_active && (
                <Button
                  variant="outline"
                  size="sm"
                  disabled={rollback.isPending}
                  onClick={() => rollBackTo(version)}
                >
                  <RotateCcw /> Roll back to this version
                </Button>
              )}
            </li>
          ))}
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
    </Page>
  );
}
