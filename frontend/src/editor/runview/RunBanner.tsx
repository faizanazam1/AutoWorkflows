/**
 * The banner over the canvas while a Run is shown: the Run's status, which graph it is drawn on,
 * whether the stream is live, and Cancel while the Run is active. Also the notice that says an
 * edit cleared the Run view.
 */
import { ExternalLink, Radio, X } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { toApiError } from "../../api/client";
import { isRunFinished, useCancelRunMutation } from "../../api/queries/runs";
import { StatusBadge } from "../../components/StatusBadge";
import { Badge } from "../../components/ui/badge";
import { Button } from "../../components/ui/button";
import { useDraft, useEditor, useEditorState } from "../store/EditorProvider";
import { missingNodeKeys, sameGraph } from "./playback";
import type { Playback } from "./usePlayback";

const STREAM_TEXT = {
  connecting: "Connecting",
  live: "Live",
  reconnecting: "Reconnecting",
  ended: "Finished",
} as const;

function SourceNote({ playback }: { playback: Playback }) {
  const draft = useDraft();
  const { source, steps } = playback;
  if (source === null) return null;
  if (source.kind === "version") {
    const same = sameGraph(source.graph, draft);
    return (
      <Badge variant={same ? "outline" : "warning"}>
        {`Version ${source.versionNo}, ${same ? "same as the Draft" : "differs from the Draft"}`}
      </Badge>
    );
  }
  const missing = missingNodeKeys(steps, draft);
  return (
    <>
      <Badge variant="outline">
        {source.kind === "draft"
          ? "Test run of your latest edits"
          : "Version unavailable, shown on the Draft"}
      </Badge>
      {missing.length > 0 && (
        <Badge variant="warning">
          {`Not in the Draft any more: ${missing.join(", ")}`}
        </Badge>
      )}
    </>
  );
}

function WaitingNote({ playback }: { playback: Playback }) {
  const waiting = playback.steps.filter((step) => step.status === "waiting");
  if (waiting.length === 0 || !playback.run) return null;
  if (isRunFinished(playback.run.status)) return null;
  const hasApproval = waiting.some((step) => step.node_type === "approval");
  return (
    <span className="text-xs text-warning">
      {`Waiting on ${waiting.map((step) => step.node_key).join(", ")}`}
      {hasApproval && (
        <>
          {" "}
          <Link to="/approvals" className="underline">
            Review approvals
          </Link>
        </>
      )}
    </span>
  );
}

export function RunBanner({ playback }: { playback: Playback }) {
  const { store } = useEditor();
  const { runId, run } = playback;
  const readOnly = useEditorState((state) => state.overlay?.graph != null);
  const cancel = useCancelRunMutation(runId ?? "");
  if (runId === null) return null;

  const active = run !== undefined && !isRunFinished(run.status);
  const failure = cancel.error ? toApiError(cancel.error).title : null;

  return (
    <section
      aria-label="Run playback"
      data-playback-banner
      className="pointer-events-auto absolute bottom-4 left-1/2 flex max-w-[calc(100%-2rem)] -translate-x-1/2 flex-wrap items-center gap-x-3 gap-y-1.5 rounded-xl border border-border bg-card/95 px-3 py-2 text-sm shadow-pop backdrop-blur"
    >
      <span className="font-medium">
        Run{" "}
        <span className="font-mono text-xs text-muted-foreground">
          {runId.slice(0, 8)}
        </span>
      </span>
      {run ? (
        <span role="status" aria-label="Run status">
          <StatusBadge status={run.status} />
        </span>
      ) : playback.failed ? (
        <span role="alert" className="text-danger">
          Could not read this Run
        </span>
      ) : (
        <span role="status" className="text-muted-foreground">
          Starting…
        </span>
      )}
      {active && (
        <span className="flex items-center gap-1 text-xs text-muted-foreground">
          <Radio className="size-3.5" aria-hidden />
          {STREAM_TEXT[playback.streamState]}
        </span>
      )}
      <SourceNote playback={playback} />
      <WaitingNote playback={playback} />
      {readOnly && (
        <span className="text-xs text-muted-foreground">
          Read-only: close to go back to the Draft
        </span>
      )}
      {run?.failure_reason && (
        <span className="max-w-72 truncate text-xs text-danger">
          {run.failure_reason}
        </span>
      )}
      {failure && (
        <span role="alert" className="text-xs text-danger">
          {failure}
        </span>
      )}
      <span className="ml-auto flex items-center gap-1.5">
        <Button variant="ghost" size="sm" asChild>
          <Link to={`/runs/${runId}`}>
            Open run <ExternalLink />
          </Link>
        </Button>
        {active && (
          <Button
            variant="outline"
            size="sm"
            disabled={cancel.isPending}
            onClick={() => cancel.mutate()}
          >
            Cancel
          </Button>
        )}
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Close run"
          onClick={() => store.setOverlay(null)}
        >
          <X />
        </Button>
      </span>
    </section>
  );
}

/** Tells the user that an edit ended the Run view, until they dismiss it or open a Run again. */
export function ClearedNotice() {
  const cleared = useEditorState((state) => state.overlayClearedByEdit);
  const [dismissed, setDismissed] = useState(false);
  useEffect(() => {
    if (cleared) setDismissed(false);
  }, [cleared]);
  if (!cleared || dismissed) return null;
  return (
    <p
      role="status"
      className="pointer-events-auto absolute bottom-4 left-1/2 flex -translate-x-1/2 items-center gap-2 rounded-xl border border-border bg-card/95 px-3 py-2 text-sm shadow-pop backdrop-blur"
    >
      Editing cleared the Run view. Test the workflow again to see new results.
      <Button
        variant="ghost"
        size="icon-sm"
        aria-label="Dismiss"
        onClick={() => setDismissed(true)}
      >
        <X />
      </Button>
    </p>
  );
}
