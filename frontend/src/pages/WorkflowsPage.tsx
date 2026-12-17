/**
 * The home page (ticket 07): a stats strip, the searchable table of Workflows, and when there are
 * none yet, the Starter workflows gallery. "New workflow" opens an empty canvas at once.
 */
import {
  FileUp,
  LayoutTemplate,
  Plus,
  Workflow as WorkflowIcon,
} from "lucide-react";
import { useState } from "react";
import { useNavigate } from "react-router";
import { toApiError } from "../api/client";
import {
  useCreateBlankWorkflow,
  useOverviewQuery,
} from "../api/queries/workflows";
import { ErrorNote, LoadingNote, Page, PageHeader } from "../components/page";
import { Button } from "../components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "../components/ui/dialog";
import { ImportDialog } from "../home/ImportDialog";
import { StarterGallery } from "../home/StarterGallery";
import { StatsStrip } from "../home/StatsStrip";
import { WorkflowTable } from "../home/WorkflowTable";

export function WorkflowsPage() {
  const navigate = useNavigate();
  const overview = useOverviewQuery("");
  const blank = useCreateBlankWorkflow();
  const [importing, setImporting] = useState(false);
  const [gallery, setGallery] = useState(false);

  const total = overview.data?.pages.flatMap((page) => page.items).length ?? 0;
  const isEmpty = overview.isSuccess && total === 0;

  function newWorkflow() {
    blank.mutate(undefined, {
      onSuccess: (workflow) => navigate(`/workflows/${workflow.id}/edit`),
    });
  }

  return (
    <Page>
      <PageHeader
        title="Workflows"
        description="How your automations are doing, and where to start the next one."
        actions={
          <>
            <Button variant="outline" onClick={() => setImporting(true)}>
              <FileUp /> Import
            </Button>
            <Button variant="outline" onClick={() => setGallery(true)}>
              <LayoutTemplate /> Starter workflows
            </Button>
            <Button onClick={newWorkflow} disabled={blank.isPending}>
              <Plus /> New workflow
            </Button>
          </>
        }
      />

      {blank.error && <ErrorNote>{toApiError(blank.error).title}</ErrorNote>}

      <StatsStrip />

      {overview.isPending && <LoadingNote>Loading workflows…</LoadingNote>}
      {overview.isError && (
        <ErrorNote>{toApiError(overview.error).title}</ErrorNote>
      )}

      {isEmpty ? (
        <section
          aria-labelledby="starters-heading"
          className="rounded-xl border border-dashed border-border px-6 py-10"
        >
          <div className="mb-6 flex flex-col items-center gap-2 text-center">
            <span className="flex size-11 items-center justify-center rounded-full bg-muted text-muted-foreground">
              <WorkflowIcon className="size-5" />
            </span>
            <h2 id="starters-heading" className="text-base font-semibold">
              No workflows yet
            </h2>
            <p className="max-w-md text-sm text-muted-foreground">
              Start from one of these working examples, or begin with an empty
              canvas.
            </p>
          </div>
          <StarterGallery />
        </section>
      ) : (
        overview.isSuccess && <WorkflowTable />
      )}

      <Dialog open={gallery} onOpenChange={setGallery}>
        <DialogContent className="max-w-3xl">
          <DialogHeader>
            <DialogTitle>Starter workflows</DialogTitle>
            <DialogDescription>
              Each one creates a Workflow you can change. Nothing runs until you
              enable it or test it.
            </DialogDescription>
          </DialogHeader>
          <StarterGallery />
        </DialogContent>
      </Dialog>

      <ImportDialog open={importing} onOpenChange={setImporting} />
    </Page>
  );
}
