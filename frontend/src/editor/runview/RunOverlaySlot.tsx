/**
 * The run overlay slot: drawn over the canvas, never part of it. PLACEHOLDER for ticket 06, which
 * replaces this file's body and may add files in this directory (playback, the Runs tab, the
 * banner, the Run stream wiring). The skeleton renders it inside a full-size layer that lets
 * pointer events through, so give each control `pointer-events-auto`.
 *
 * Until ticket 06 it holds the existing Test Run panel.
 */
import { useEditor } from "../store/EditorProvider";
import { TestRunPanel } from "./TestRunPanel";

export function RunOverlaySlot() {
  const { workflowId, store } = useEditor();
  return (
    <div className="pointer-events-auto absolute right-3 bottom-3 left-3 mx-auto max-w-2xl">
      <TestRunPanel
        workflowId={workflowId}
        flush={() => store.flush()}
        onProblems={(problems) => store.setIssues(problems)}
      />
    </div>
  );
}
