import { ChevronDown, ChevronRight } from "lucide-react";
import { useState } from "react";
import { cn } from "../../lib/cn";

/** A collapsible JSON viewer. Objects and lists open to a depth of two, the rest on demand. */
export function JsonTree({ value }: { value: unknown }) {
  return (
    <div className="font-mono text-xs leading-5">
      <JsonNode name={null} value={value} depth={0} />
    </div>
  );
}

function scalarClass(value: unknown): string {
  if (typeof value === "string") return "text-success";
  if (typeof value === "number") return "text-info";
  if (typeof value === "boolean") return "text-warning";
  return "text-muted-foreground";
}

function scalarText(value: unknown): string {
  if (typeof value === "string") return JSON.stringify(value);
  if (value === undefined) return "undefined";
  return String(value);
}

function JsonNode({
  name,
  value,
  depth,
}: {
  name: string | null;
  value: unknown;
  depth: number;
}) {
  const [open, setOpen] = useState(depth < 2);
  const isList = Array.isArray(value);
  const isObject = typeof value === "object" && value !== null;
  const label =
    name === null ? null : <span className="text-foreground/80">{name}: </span>;

  if (!isObject) {
    return (
      <div className="pl-4 break-all">
        {label}
        <span className={scalarClass(value)}>{scalarText(value)}</span>
      </div>
    );
  }

  const entries: [string, unknown][] = isList
    ? (value as unknown[]).map((item, index) => [String(index), item])
    : Object.entries(value as Record<string, unknown>);
  const summary = isList ? `[${entries.length}]` : `{${entries.length}}`;
  const Chevron = open ? ChevronDown : ChevronRight;

  return (
    <div>
      <button
        type="button"
        className="flex items-center gap-0.5 rounded text-left hover:bg-accent"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        aria-label={`${open ? "Collapse" : "Expand"} ${name ?? "root"}`}
      >
        <Chevron
          className="size-3.5 shrink-0 text-muted-foreground"
          aria-hidden
        />
        {label}
        <span className="text-muted-foreground">{summary}</span>
      </button>
      {open && (
        <div className={cn("ml-2 border-l border-border pl-1.5")}>
          {entries.length === 0 ? (
            <div className="pl-4 text-muted-foreground">empty</div>
          ) : (
            entries.map(([key, item]) => (
              <JsonNode key={key} name={key} value={item} depth={depth + 1} />
            ))
          )}
        </div>
      )}
    </div>
  );
}
