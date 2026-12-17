import { ArrowRight, Info, Play } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { toApiError } from "../../api/client";
import { useManualRun } from "../../api/queries/triggers";
import { ErrorNote } from "../../components/page";
import { Button } from "../../components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "../../components/ui/dialog";
import { Label, Textarea } from "../../components/ui/input";

/**
 * Starts a manual Run of the published Version with a payload the user writes. It says so when the
 * Workflow has no published Version, and links to the Run it started.
 */
export function ManualRunDialog({
  workflowId,
  published,
  open,
  onOpenChange,
}: {
  workflowId: string;
  published: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const run = useManualRun(workflowId);
  const [text, setText] = useState("{\n  \n}");
  const [problem, setProblem] = useState<string | null>(null);

  function start() {
    let payload: unknown;
    try {
      payload = text.trim() === "" ? {} : JSON.parse(text);
    } catch {
      setProblem("The payload is not valid JSON.");
      return;
    }
    if (
      typeof payload !== "object" ||
      payload === null ||
      Array.isArray(payload)
    ) {
      setProblem(
        'The payload must be a JSON object, for example {"name": "Ada"}.',
      );
      return;
    }
    setProblem(null);
    run.mutate(payload as Record<string, unknown>);
  }

  function close(next: boolean) {
    if (!next) {
      run.reset();
      setProblem(null);
    }
    onOpenChange(next);
  }

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent aria-describedby="manual-run-description">
        <DialogHeader>
          <DialogTitle>Run manually</DialogTitle>
          <DialogDescription id="manual-run-description">
            Starts a run of the published version. The payload is what a trigger
            would send as <code className="font-mono text-xs">trigger</code>.
          </DialogDescription>
        </DialogHeader>

        {!published && (
          <p
            role="status"
            className="flex items-start gap-2 rounded-lg border border-warning/30 bg-warning/10 px-3 py-2 text-sm text-warning"
          >
            <Info className="mt-0.5 size-4 shrink-0" />
            This workflow has no published version yet. Publish it first, then
            run it by hand. To try the draft instead, use Test workflow.
          </p>
        )}

        <div className="grid gap-1.5">
          <Label htmlFor="manual-payload">Payload (JSON)</Label>
          <Textarea
            id="manual-payload"
            rows={7}
            spellCheck={false}
            value={text}
            disabled={!published}
            onChange={(event) => setText(event.target.value)}
          />
        </div>

        {problem && <ErrorNote>{problem}</ErrorNote>}
        {run.isError && <ErrorNote>{toApiError(run.error).title}</ErrorNote>}
        {run.isSuccess && (
          <p
            role="status"
            className="flex items-center justify-between rounded-lg border border-success/30 bg-success/10 px-3 py-2 text-sm text-success"
          >
            Run started.
            <Link
              to={`/runs/${run.data.id}`}
              className="inline-flex items-center gap-1 font-medium underline-offset-4 hover:underline"
            >
              Open the run <ArrowRight className="size-3.5" />
            </Link>
          </p>
        )}

        <DialogFooter>
          <Button variant="ghost" onClick={() => close(false)}>
            Close
          </Button>
          <Button disabled={!published || run.isPending} onClick={start}>
            <Play /> {run.isPending ? "Starting..." : "Run"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
