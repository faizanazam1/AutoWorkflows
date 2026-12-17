/**
 * The panel slot: the large slide-over that opens when a Node is double-clicked ("node opened" is
 * `openedNodeKey` in the store). It takes no space in the layout: it renders through a portal.
 */
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetTitle,
} from "../../components/ui/sheet";
import { useDraft, useEditor, useEditorState } from "../store/EditorProvider";
import { NodePanel } from "./NodePanel";

export function PanelSlot() {
  const { store } = useEditor();
  const draft = useDraft();
  const openedKey = useEditorState((state) => state.openedNodeKey);
  // A key that is not a Node of the Draft (a Trigger card is double-clicked too) opens nothing.
  const node = draft.nodes.find((candidate) => candidate.key === openedKey);
  const close = () => store.openNode(null);

  return (
    <div data-slot="panel" className="contents">
      <Sheet
        open={node !== undefined}
        onOpenChange={(open) => !open && close()}
      >
        <SheetContent
          size="xl"
          aria-describedby="node-panel-description"
          // Do not jump into the name field: opening a panel should not start a rename.
          onOpenAutoFocus={(event) => event.preventDefault()}
          className="w-[min(1320px,94vw)] max-w-none gap-0"
        >
          <SheetTitle className="sr-only">
            {node ? `Configure ${node.key}` : "Configure node"}
          </SheetTitle>
          <SheetDescription id="node-panel-description" className="sr-only">
            Edit the node's parameters and settings beside the data of the last
            run.
          </SheetDescription>
          {node && <NodePanel key={node.key} node={node} onClose={close} />}
        </SheetContent>
      </Sheet>
    </div>
  );
}
