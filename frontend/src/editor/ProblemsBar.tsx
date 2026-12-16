import { AlertTriangle, ChevronDown, ChevronUp } from "lucide-react";
import { useState } from "react";
import { useEditor, useEditorState } from "./store/EditorProvider";

/**
 * The validation problems of the Draft, as the server last reported them. Clicking a problem that
 * names a Node selects that Node. Renders nothing when there are none.
 */
export function ProblemsBar() {
  const { store } = useEditor();
  const issues = useEditorState((state) => state.issues);
  const [open, setOpen] = useState(true);
  if (issues.length === 0) return null;

  return (
    <div className="border-b border-danger/30 bg-danger/8 px-4 py-2 text-sm">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="flex items-center gap-2 font-medium text-danger"
      >
        <AlertTriangle className="size-4" />
        {issues.length} {issues.length === 1 ? "problem" : "problems"} to fix
        before publishing
        {open ? (
          <ChevronUp className="size-4" />
        ) : (
          <ChevronDown className="size-4" />
        )}
      </button>
      {open && (
        <ul
          aria-label="Problems"
          className="mt-1.5 max-h-28 space-y-0.5 overflow-y-auto pl-6"
        >
          {issues.map((issue) => (
            <li key={`${issue.path}|${issue.code}|${issue.message}`}>
              {issue.node_key !== undefined && (
                <button
                  type="button"
                  className="mr-1.5 rounded bg-danger/15 px-1.5 py-0.5 font-mono text-xs text-danger hover:bg-danger/25"
                  onClick={() => store.selectNode(issue.node_key ?? null)}
                >
                  {issue.node_key}
                </button>
              )}
              <span className="text-foreground/90">{issue.message}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
