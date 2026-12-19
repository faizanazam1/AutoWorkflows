import { Check, Copy, Database } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Button } from "../../components/ui/button";
import { toast } from "../../components/ui/toast";
import { JsonTree } from "./JsonTree";

/**
 * One data pane of the panel (Input or Output): a title, an optional chooser, and the last Run's
 * value as a collapsible JSON tree with a copy button. With no Run yet it says so.
 */
export function DataPane({
  title,
  hint,
  chooser,
  hasData,
  value,
  emptyTitle,
  emptyText,
  error,
  badge,
}: {
  title: string;
  hint?: string;
  chooser?: ReactNode;
  hasData: boolean;
  value: unknown;
  emptyTitle: string;
  emptyText: string;
  /** A failure to show instead of the value (an Output pane of a failed Step). */
  error?: unknown;
  /** A short marker beside the title, such as a warning about what the value means. */
  badge?: ReactNode;
}) {
  const [copied, setCopied] = useState(false);
  const shown = error !== undefined && error !== null ? error : value;

  async function copy() {
    try {
      await navigator.clipboard.writeText(JSON.stringify(shown, null, 2));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error("Could not copy to the clipboard.");
    }
  }

  return (
    <section
      aria-label={title}
      className="flex min-h-0 min-w-0 flex-col bg-muted/20"
    >
      <header className="flex items-center justify-between gap-2 border-b border-border px-4 py-2.5">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
            <h3 className="text-sm font-semibold">{title}</h3>
            {badge}
          </div>
          {hint && (
            <p className="truncate text-xs text-muted-foreground">{hint}</p>
          )}
        </div>
        {hasData && (
          <Button
            variant="ghost"
            size="sm"
            className="shrink-0"
            aria-label={`Copy ${title.toLowerCase()}`}
            onClick={() => void copy()}
          >
            {copied ? <Check /> : <Copy />}
            {copied ? "Copied" : "Copy"}
          </Button>
        )}
      </header>
      {chooser && (
        <div className="border-b border-border px-4 py-2">{chooser}</div>
      )}
      <div className="min-h-0 flex-1 overflow-auto p-4">
        {hasData ? (
          <div
            className={
              error !== undefined && error !== null ? "text-danger" : undefined
            }
          >
            <JsonTree value={shown} />
          </div>
        ) : (
          <div className="flex h-full min-h-40 flex-col items-center justify-center gap-2 text-center">
            <span className="flex size-10 items-center justify-center rounded-full bg-muted text-muted-foreground">
              <Database className="size-4" />
            </span>
            <p className="text-sm font-medium">{emptyTitle}</p>
            <p className="max-w-56 text-xs text-muted-foreground">
              {emptyText}
            </p>
          </div>
        )}
      </div>
    </section>
  );
}
