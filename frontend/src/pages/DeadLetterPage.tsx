import { AlertOctagon } from "lucide-react";
import { Link } from "react-router";
import { toApiError } from "../api/client";
import { useDeadLetterQuery } from "../api/queries/runs";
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
  const deadLetter = useDeadLetterQuery();
  const items = deadLetter.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <Page>
      <PageHeader
        title="Failed runs"
        description="Failed steps in failed runs that have not been replayed."
      />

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
                <td>{timeText(item.failed_at)}</td>
                <td>
                  <Link
                    to={`/runs/${item.run_id}`}
                    className="text-brand hover:underline"
                  >
                    View run
                  </Link>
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
