import { Loader2 } from "lucide-react";
import { useNavigate } from "react-router";
import { toApiError } from "../api/client";
import {
  useCreateFromStarterMutation,
  useStartersQuery,
} from "../api/queries/workflows";
import type { Starter } from "../api/workflows";
import { ErrorNote, LoadingNote } from "../components/page";
import { Button } from "../components/ui/button";

/**
 * The Starter workflows gallery: name, a one-line description, a small preview and what else the
 * Starter creates. Choosing one creates its Workflow and opens it in the editor.
 */
export function StarterGallery() {
  const navigate = useNavigate();
  const starters = useStartersQuery();
  const create = useCreateFromStarterMutation();
  const names = new Map((starters.data ?? []).map((s) => [s.key, s.name]));

  function choose(starter: Starter) {
    create.mutate(starter.key, {
      onSuccess: (workflow) => navigate(`/workflows/${workflow.id}/edit`),
    });
  }

  const failure = create.error ?? starters.error;

  return (
    <div className="flex flex-col gap-3">
      {failure && <ErrorNote>{toApiError(failure).title}</ErrorNote>}
      {starters.isPending && (
        <LoadingNote>Loading starter workflows…</LoadingNote>
      )}
      <ul className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
        {(starters.data ?? []).map((starter) => {
          const creating = create.isPending && create.variables === starter.key;
          const also = starter.requires
            .map((key) => names.get(key) ?? key)
            .join(", ");
          return (
            <li
              key={starter.key}
              className="flex flex-col gap-3 rounded-xl border border-border bg-card p-4"
            >
              <SchematicPreview count={starter.node_count} />
              <div className="flex flex-1 flex-col gap-1">
                <h3 className="text-sm font-semibold">{starter.name}</h3>
                <p className="text-sm text-muted-foreground">
                  {starter.description}
                </p>
                {also && (
                  <p className="text-xs text-muted-foreground">
                    Also creates: {also}
                  </p>
                )}
              </div>
              <Button
                variant="outline"
                size="sm"
                className="self-start"
                disabled={create.isPending}
                onClick={() => choose(starter)}
              >
                {creating && <Loader2 className="animate-spin-slow" />}
                {creating ? "Creating…" : `Use ${starter.name}`}
              </Button>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/**
 * A small schematic of the graph: one tile per Node, joined in a row. The Starter list carries
 * only the Node count, not the graph, so this shows the size, not the wiring.
 */
function SchematicPreview({ count }: { count: number }) {
  const shown = Math.max(1, Math.min(count, 8));
  const gap = 28;
  const tile = 16;
  const width = shown * gap + tile;
  return (
    <svg
      aria-hidden="true"
      viewBox={`0 0 ${width} 24`}
      className="h-6 w-full overflow-visible"
      preserveAspectRatio="xMinYMid meet"
    >
      {Array.from({ length: shown - 1 }, (_, index) => (
        <line
          // biome-ignore lint/suspicious/noArrayIndexKey: a fixed schematic
          key={`edge-${index}`}
          x1={index * gap + tile}
          y1={12}
          x2={(index + 1) * gap}
          y2={12}
          className="stroke-border"
          strokeWidth={2}
        />
      ))}
      {Array.from({ length: shown }, (_, index) => (
        <rect
          // biome-ignore lint/suspicious/noArrayIndexKey: a fixed schematic
          key={`node-${index}`}
          x={index * gap}
          y={4}
          width={tile}
          height={tile}
          rx={4}
          className="fill-primary/25 stroke-primary"
          strokeWidth={1.5}
        />
      ))}
    </svg>
  );
}
