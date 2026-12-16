import { Loader2 } from "lucide-react";
import { useParams } from "react-router";
import { toApiError } from "../api/client";
import { useNodeTypesQuery } from "../api/queries/nodeTypes";
import { useWorkflowQuery } from "../api/queries/workflows";
import { Editor } from "../editor/Editor";

/**
 * The editor route (/workflows/:id/edit). It waits for the Workflow and the Node catalog, then
 * mounts the editor. The editor is keyed by the Workflow id, so opening another one starts fresh.
 * The whole page is the editor: it fills the main area with no padding.
 */
export function WorkflowEditorPage() {
  const { id = "" } = useParams();
  const workflow = useWorkflowQuery(id);
  const nodeTypes = useNodeTypesQuery();

  const failure = workflow.isError
    ? workflow.error
    : nodeTypes.isError
      ? nodeTypes.error
      : null;
  if (failure !== null) {
    return (
      <p role="alert" className="p-6 text-sm text-danger">
        {toApiError(failure).title}
      </p>
    );
  }
  if (!workflow.data || !nodeTypes.data) {
    return (
      <p className="flex items-center gap-2 p-6 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin-slow" /> Loading the workflow…
      </p>
    );
  }
  return (
    <Editor
      key={workflow.data.id}
      workflow={workflow.data}
      nodeTypes={nodeTypes.data}
    />
  );
}
