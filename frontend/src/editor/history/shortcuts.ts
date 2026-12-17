/** The keyboard shortcuts of the editor, in the order the cheat sheet lists them. */
export interface ShortcutGroup {
  title: string;
  items: { keys: string[]; label: string }[];
}

export const SHORTCUT_GROUPS: ShortcutGroup[] = [
  {
    title: "Edit",
    items: [
      { keys: ["Ctrl", "Z"], label: "Undo" },
      { keys: ["Ctrl", "Shift", "Z"], label: "Redo" },
      { keys: ["Ctrl", "C"], label: "Copy the selected nodes" },
      { keys: ["Ctrl", "X"], label: "Cut the selected nodes" },
      { keys: ["Ctrl", "V"], label: "Paste" },
      { keys: ["Ctrl", "D"], label: "Duplicate the selected nodes" },
      { keys: ["Delete"], label: "Delete the selection" },
    ],
  },
  {
    title: "Canvas",
    items: [
      { keys: ["N"], label: "Add a step (after the selected node)" },
      { keys: ["Ctrl", "A"], label: "Select everything" },
      { keys: ["Esc"], label: "Clear the selection" },
      { keys: ["Shift", "Alt", "T"], label: "Tidy up the layout" },
      { keys: ["Shift", "drag"], label: "Select several nodes" },
      { keys: ["Double-click"], label: "Open a node" },
      { keys: ["?"], label: "Show this list" },
    ],
  },
];
