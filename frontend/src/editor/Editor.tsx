import type { NodeTypeInfo, Workflow } from "../api/types";
import { TooltipProvider } from "../components/ui/tooltip";
import { EditorSkeleton } from "./EditorSkeleton";
import { EditorProvider } from "./store/EditorProvider";

/**
 * The visual editor for one Workflow's Draft: the store and catalog provider around the skeleton.
 * The route (pages/WorkflowEditorPage.tsx) keys it by Workflow id, so opening another Workflow
 * starts fresh.
 */
export function Editor({
  workflow,
  nodeTypes,
}: {
  workflow: Workflow;
  nodeTypes: readonly NodeTypeInfo[];
}) {
  return (
    <TooltipProvider>
      <EditorProvider workflow={workflow} nodeTypes={nodeTypes}>
        <EditorSkeleton />
      </EditorProvider>
    </TooltipProvider>
  );
}
