import { Link } from "react-router";
import type { WorkflowOverviewItem } from "../api/workflows";
import { StatusBadge } from "../components/StatusBadge";
import { Switch } from "../components/ui/switch";
import { Hint } from "../components/ui/tooltip";
import { triggerVisualFor } from "../editor/nodeVisuals";
import { relativeTime, successRateText, triggerKindOf } from "./format";
import { RowMenu } from "./RowMenu";

/** One Workflow in the dashboard table. The row's actions are passed in, so the table owns them. */
export function WorkflowRow({
  item,
  onToggle,
  onDuplicate,
  onExport,
  onArchive,
}: {
  item: WorkflowOverviewItem;
  onToggle: () => void;
  onDuplicate: () => void;
  onExport: () => void;
  onArchive: () => void;
}) {
  const editorHref = `/workflows/${item.id}/edit`;
  const lastRun = item.last_run;

  return (
    <tr>
      <td>
        <Link to={editorHref} className="font-medium hover:underline">
          {item.name}
        </Link>
        <p className="text-xs text-muted-foreground">
          Updated {relativeTime(item.updated_at)}
          {item.published ? "" : " · Not published"}
        </p>
      </td>
      <td>
        <div className="flex items-center gap-2">
          <Switch
            checked={item.enabled}
            aria-label={`${item.enabled ? "Disable" : "Enable"} ${item.name}`}
            onCheckedChange={onToggle}
          />
          <span className="text-xs text-muted-foreground">
            {item.enabled ? "On" : "Off"}
          </span>
        </div>
      </td>
      <td>
        {item.trigger_kinds.length === 0 ? (
          <span className="text-xs text-muted-foreground">None</span>
        ) : (
          <ul aria-label="Triggers" className="flex items-center gap-1.5">
            {item.trigger_kinds.map((kind) => {
              const visual = triggerVisualFor(triggerKindOf(kind));
              const Icon = visual.icon;
              return (
                <li key={kind}>
                  <Hint label={visual.label}>
                    <span
                      role="img"
                      aria-label={visual.label}
                      className="inline-flex size-6 items-center justify-center rounded-md"
                      style={{
                        color: visual.color,
                        backgroundColor: `${visual.color}1f`,
                      }}
                    >
                      <Icon className="size-3.5" />
                    </span>
                  </Hint>
                </li>
              );
            })}
          </ul>
        )}
      </td>
      <td>
        {lastRun ? (
          <div className="flex items-center gap-2">
            <StatusBadge status={lastRun.status} />
            <span className="text-xs text-muted-foreground">
              {relativeTime(lastRun.at)}
            </span>
          </div>
        ) : (
          <span className="text-xs text-muted-foreground">No runs yet</span>
        )}
      </td>
      <td>
        <span
          className="tabular-nums"
          title={`${item.runs_7d} ${item.runs_7d === 1 ? "run" : "runs"} in the last 7 days`}
        >
          {successRateText(item.success_rate_7d)}
        </span>
      </td>
      <td className="text-right">
        <RowMenu
          name={item.name}
          editorHref={editorHref}
          versionsHref={`/workflows/${item.id}/versions`}
          onDuplicate={onDuplicate}
          onExport={onExport}
          onArchive={onArchive}
        />
      </td>
    </tr>
  );
}
