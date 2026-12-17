import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertOctagon, RotateCw } from "lucide-react";
import { Link, useNavigate } from "react-router";
import { toApiError } from "../api/client";
import {
  deadLetterKey,
  runHistoryKey,
  useDeadLetterQuery,
} from "../api/queries/runs";
import { replayRun } from "../api/runs";
import type { DeadLetterItem } from "../api/types";
import {
  DataTable,
  ErrorNote,
  LoadingNote,
  Page,
  PageHeader,
} from "../components/page";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";
import { errorSummary, timeText } from "./runFormat";

/**
 * Failed runs: unhandled failures in failed Runs that no Replay has been made of (the
 * dead-letter queue). The route is /failed-runs.
 */
export function DeadLetterPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const deadLetter = useDeadLetterQuery();
  const replay = useMutation({
    mutationFn: (item: DeadLetterItem) => replayRun(item.run_id, item.node_key),
    onSuccess: (next) => {
      void queryClient.invalidateQueries({ queryKey: deadLetterKey });
      void queryClient.invalidateQueries({ queryKey: runHistoryKey });
      navigate(`/runs/${next.id}`);
    },
  });
  const items = deadLetter.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <Page>
      <PageHeader
        title="Failed runs"
        description="Failed steps in failed runs that have not been replayed."
      />

      {replay.error && <ErrorNote>{toApiError(replay.error).title}</ErrorNote>}
      {deadLetter.error && (
        <ErrorNote>{toApiError(deadLetter.error).title}</ErrorNote>
      )}
      {deadLetter.isPending && <LoadingNote>Loading failed runs…</LoadingNote>}

      {deadLetter.isSuccess && items.length === 0 && (
        <EmptyState
          icon={AlertOctagon}
          title="Nothing is waiting here."
          description="Failed runs that have not been replayed will show up in this list."
        />
      )}

      {items.length > 0 && (
        <DataTable>
          <thead>
            <tr>
              <th scope="col">Workflow</th>
              <th scope="col">Step</th>
              <th scope="col">Error</th>
              <th scope="col">Failed at</th>
              <th scope="col">Run</th>
              <th scope="col">Replay</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => (
              <tr key={item.step_id}>
                <td className="font-medium">{item.workflow_name}</td>
                <td>
                  {item.node_key}{" "}
                  <span className="text-muted-foreground">
                    ({item.node_type})
                  </span>
                </td>
                <td className="max-w-xs truncate text-danger">
                  {errorSummary(item.error)}
                </td>
                <td className="whitespace-nowrap">
                  {timeText(item.failed_at)}
                </td>
                <td>
                  <Link
                    to={`/runs/${item.run_id}`}
                    className="whitespace-nowrap text-brand hover:underline"
                  >
                    View run
                  </Link>
                </td>
                <td>
                  <Button
                    size="sm"
                    variant="outline"
                    aria-label={`Replay from ${item.node_key}`}
                    disabled={replay.isPending}
                    onClick={() => replay.mutate(item)}
                  >
                    <RotateCw /> Replay from {item.node_key}
                  </Button>
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}

      {deadLetter.hasNextPage && (
        <Button
          variant="outline"
          className="mt-4"
          onClick={() => void deadLetter.fetchNextPage()}
          disabled={deadLetter.isFetchingNextPage}
        >
          Load more
        </Button>
      )}
    </Page>
  );
}
