import { useBodyUpdatesQuery } from "../api/queries";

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
    <div role="status" className="banner">
      <p>
        {newer.length === 1
          ? "A Body Workflow has a newer version."
          : "Some Body Workflows have newer versions."}{" "}
        Publish this workflow again to pick them up.
      </p>
      <ul>
        {newer.map((update) => (
          <li key={update.workflow_id}>
            {update.name}: version {update.active_version_no} is active, this
            workflow uses version {update.pinned_version_no}.
          </li>
        ))}
      </ul>
    </div>
  );
}
