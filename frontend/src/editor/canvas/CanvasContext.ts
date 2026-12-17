/**
 * What a tile or an Edge needs from the canvas that React Flow's node data does not carry: open
 * the picker, delete a Node, and whether the graph can be edited at all.
 */
import { createContext, useContext } from "react";
import type { AddRequest } from "../addNode";

export interface CanvasActions {
  /** True while a past Run is shown on its own Version: nothing can be edited. */
  readOnly: boolean;
  openPicker: (request: AddRequest) => void;
  deleteNode: (key: string) => void;
}

const NOOP: CanvasActions = {
  readOnly: true,
  openPicker: () => undefined,
  deleteNode: () => undefined,
};

export const CanvasActionsContext = createContext<CanvasActions>(NOOP);

export function useCanvasActions(): CanvasActions {
  return useContext(CanvasActionsContext);
}
