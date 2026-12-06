import { useParams } from "react-router";
import { toApiError } from "../api/client";
import { useNodeTypesQuery, useWorkflowQuery } from "../api/queries";
import { DraftEditor } from "../editor/DraftEditor";

/**
 * The editor route (/workflows/:id/edit). It waits for the Workflow and the Node catalog, then
 * mounts the editor. The editor is keyed by the Workflow id, so opening another one starts fresh.
 */
export function WorkflowEditorPage() {
  const { id = "" } = useParams();
  const workflow = useWorkflowQuery(id);
  const nodeTypes = useNodeTypesQuery();

  if (workflow.isError) {
    return <p role="alert">{toApiError(workflow.error).title}</p>;
  }
  if (nodeTypes.isError) {
    return <p role="alert">{toApiError(nodeTypes.error).title}</p>;
  }
  if (!workflow.data || !nodeTypes.data) {
    return <p>Loading the workflow…</p>;
  }
  return (
    <DraftEditor
      key={workflow.data.id}
      workflow={workflow.data}
      nodeTypes={nodeTypes.data}
    />
  );
}
