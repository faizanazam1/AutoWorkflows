/**
 * The editor's layout: a top bar, banners, and three named slots.
 *
 *   canvas       editor/canvas/CanvasSlot.tsx          ticket 04
 *   panel        editor/panel/PanelSlot.tsx            ticket 05
 *   run overlay  editor/runview/RunOverlaySlot.tsx     ticket 06
 *
 * Plus two mount points: `RunControls` (top bar, ticket 06) and `EditorShortcuts` (keyboard and
 * clipboard, ticket 04). Tickets replace the bodies of those files and never edit this one.
 */
import { BodyUpdatesBanner } from "./BodyUpdatesBanner";
import { CanvasSlot } from "./canvas/CanvasSlot";
import { EditorShortcuts } from "./history/EditorShortcuts";
import { ProblemsBar } from "./ProblemsBar";
import { PanelSlot } from "./panel/PanelSlot";
import { RunOverlaySlot } from "./runview/RunOverlaySlot";
import { useEditor } from "./store/EditorProvider";
import { TopBar } from "./TopBar";

export function EditorSkeleton() {
  const { workflowId } = useEditor();
  return (
    <div className="flex h-full min-h-0 flex-col" data-editor>
      <TopBar />
      <BodyUpdatesBanner workflowId={workflowId} />
      <ProblemsBar />
      <div className="flex min-h-0 flex-1">
        <div className="relative min-w-0 flex-1">
          <CanvasSlot />
          <div
            data-slot="run-overlay"
            className="pointer-events-none absolute inset-0 z-20"
          >
            <RunOverlaySlot />
          </div>
        </div>
        <PanelSlot />
      </div>
      <EditorShortcuts />
    </div>
  );
}
