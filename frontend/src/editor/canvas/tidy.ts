import { useCallback } from "react";
import { tidyLayout } from "../layout";
import { useEditor } from "../store/EditorProvider";
import { useCanvasUi } from "./canvasUi";
import { defaultCardPositions, useTriggerCards } from "./triggerCards";

/** Lays the graph out left to right in one undo step, puts Trigger cards in front, fits the view. */
export function useTidyUp(): () => void {
  const { store } = useEditor();
  const ui = useCanvasUi();
  const cards = useTriggerCards();
  return useCallback(() => {
    const state = store.getState();
    if (state.overlay?.graph) return;
    const tidied = tidyLayout(state.draft);
    store.commit(tidied, { keepOverlay: false });
    if (cards.length > 0) {
      store.updateView({
        triggerPositions: {
          ...store.getState().view.triggerPositions,
          ...defaultCardPositions(tidied, cards),
        },
      });
    }
    ui.requestFitView();
  }, [store, ui, cards]);
}
