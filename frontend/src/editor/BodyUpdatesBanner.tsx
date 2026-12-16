import { RefreshCw } from "lucide-react";
import { useBodyUpdatesQuery } from "../api/queries/workflows";

/**
 * Names the Body Workflows that have a newer active version than the one this Workflow's active
 * Version pinned (ADR-0009). Re-publishing picks them up. Renders nothing when none has moved on.
 * A Body that was rolled back to an older version is not named: it is not newer.
 */
export function BodyUpdatesBanner({ workflowId }: { workflowId: string }) {
  const updates = useBodyUpdatesQuery(workflowId);
  const newer = (updates.data ?? []).filter(
    (update) => update.active_version_no > update.pinned_version_no,
  );
  if (newer.length === 0) return null;

  return (
    <div
      role="status"
      className="flex items-start gap-3 border-b border-warning/30 bg-warning/10 px-4 py-2 text-sm"
    >
      <RefreshCw className="mt-0.5 size-4 shrink-0 text-warning" />
      <div>
        <p>
          {newer.length === 1
            ? "A Body Workflow has a newer version."
            : "Some Body Workflows have newer versions."}{" "}
          Publish this workflow again to pick them up.
        </p>
        <ul className="mt-1 list-disc pl-5 text-muted-foreground">
          {newer.map((update) => (
            <li key={update.workflow_id}>
              {update.name}: version {update.active_version_no} is active, this
              workflow uses version {update.pinned_version_no}.
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
