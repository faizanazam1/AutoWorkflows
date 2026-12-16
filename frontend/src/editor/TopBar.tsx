/**
 * The editor's top bar: back to the Workflows page, the editable Workflow name, the save state,
 * the run controls (ticket 06's slot), undo and redo, Versions and Publish.
 */
import {
  AlertCircle,
  ArrowLeft,
  Check,
  History,
  Loader2,
  Redo2,
  Rocket,
  Undo2,
  X,
} from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { toApiError } from "../api/client";
import {
  usePublishMutation,
  useRenameWorkflowMutation,
} from "../api/queries/workflows";
import { Button } from "../components/ui/button";
import { toast } from "../components/ui/toast";
import { Hint } from "../components/ui/tooltip";
import type { SaveState } from "./draftSaver";
import { RunControls } from "./runview/RunControls";
import { useEditor, useEditorState } from "./store/EditorProvider";

function statusText(state: SaveState, problems: number): string {
  switch (state.status) {
    case "idle":
      return "";
    case "pending":
      return "Unsaved changes";
    case "saving":
      return "Saving…";
    case "saved":
      if (problems === 0) return "All changes saved";
      return `Saved, ${problems} ${problems === 1 ? "problem" : "problems"}`;
    case "error":
      return `Not saved: ${toApiError(state.error).title}`;
  }
}

function SaveStatus() {
  const saveState = useEditorState((state) => state.saveState);
  const problems = useEditorState((state) => state.issues.length);
  const text = statusText(saveState, problems);
  const Icon =
    saveState.status === "saving"
      ? Loader2
      : saveState.status === "error"
        ? AlertCircle
        : saveState.status === "saved"
          ? Check
          : null;
  const tone =
    saveState.status === "error" ? "text-danger" : "text-muted-foreground";
  return (
    <span
      role="status"
      className={`flex min-w-0 items-center gap-1.5 text-xs ${tone}`}
    >
      {text !== "" && Icon && (
        <Icon
          className={`size-3.5 shrink-0 ${saveState.status === "saving" ? "animate-spin-slow" : ""}`}
        />
      )}
      <span className="truncate">{text}</span>
    </span>
  );
}

/** The Workflow's name: click to rename, Enter or leaving the field saves, Escape cancels. */
function WorkflowName() {
  const { workflow, workflowId } = useEditor();
  const rename = useRenameWorkflowMutation(workflowId);
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(workflow.name);

  function startEditing() {
    setValue(workflow.name);
    setEditing(true);
  }

  function commit(event?: FormEvent) {
    event?.preventDefault();
    const name = value.trim();
    setEditing(false);
    if (name === "" || name === workflow.name) return;
    rename.mutate(name, {
      onError: (error) => toast.error(toApiError(error).title),
    });
  }

  if (editing) {
    return (
      <form onSubmit={commit} className="min-w-0">
        <input
          aria-label="Workflow name"
          // biome-ignore lint/a11y/noAutofocus: the field appears because the user asked to rename.
          autoFocus
          value={value}
          maxLength={100}
          onChange={(event) => setValue(event.target.value)}
          onBlur={() => commit()}
          onKeyDown={(event) => {
            if (event.key === "Escape") setEditing(false);
          }}
          className="h-8 w-64 max-w-full text-sm font-semibold"
        />
      </form>
    );
  }
  return (
    <h1 className="min-w-0 text-sm font-semibold">
      <button
        type="button"
        title="Rename workflow"
        onClick={startEditing}
        className="max-w-72 truncate rounded-md px-2 py-1 transition-colors hover:bg-accent"
      >
        {workflow.name}
      </button>
    </h1>
  );
}

export function TopBar() {
  const { store, workflowId } = useEditor();
  const canUndo = useEditorState((state) => state.canUndo);
  const canRedo = useEditorState((state) => state.canRedo);
  const publish = usePublishMutation(workflowId);
  const [failure, setFailure] = useState<string | null>(null);

  async function publishDraft() {
    setFailure(null);
    try {
      await store.flush();
      const version = await publish.mutateAsync();
      store.setIssues([]);
      toast.success(`Published version ${version.version_no}.`);
    } catch (error) {
      const problem = toApiError(error);
      store.setIssues(problem.errors);
      setFailure(problem.title);
    }
  }

  return (
    <>
      <header
        data-slot="top-bar"
        className="flex h-12 shrink-0 items-center gap-3 border-b border-border bg-card px-3"
      >
        <Hint label="All workflows">
          <Button variant="ghost" size="icon-sm" asChild>
            <Link to="/workflows" aria-label="Workflows">
              <ArrowLeft />
            </Link>
          </Button>
        </Hint>
        <WorkflowName />
        <SaveStatus />

        <div className="mx-auto flex items-center gap-2">
          <RunControls />
        </div>

        <div className="flex items-center gap-1">
          <Hint label="Undo">
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="Undo"
              disabled={!canUndo}
              onClick={() => store.undo()}
            >
              <Undo2 />
            </Button>
          </Hint>
          <Hint label="Redo">
            <Button
              variant="ghost"
              size="icon-sm"
              aria-label="Redo"
              disabled={!canRedo}
              onClick={() => store.redo()}
            >
              <Redo2 />
            </Button>
          </Hint>
          <Hint label="Version history">
            <Button variant="ghost" size="icon-sm" asChild>
              <Link
                to={`/workflows/${workflowId}/versions`}
                aria-label="Versions"
              >
                <History />
              </Link>
            </Button>
          </Hint>
          <Button
            className="ml-1"
            onClick={() => void publishDraft()}
            disabled={publish.isPending}
          >
            <Rocket />
            {publish.isPending ? "Publishing…" : "Publish"}
          </Button>
        </div>
      </header>

      {failure && (
        <p
          role="alert"
          className="flex items-center gap-2 border-b border-danger/30 bg-danger/10 px-4 py-2 text-sm text-danger"
        >
          <AlertCircle className="size-4 shrink-0" />
          <span className="flex-1">{failure}</span>
          <button
            type="button"
            aria-label="Dismiss"
            onClick={() => setFailure(null)}
            className="rounded p-0.5 hover:bg-danger/20"
          >
            <X className="size-4" />
          </button>
        </p>
      )}
    </>
  );
}
