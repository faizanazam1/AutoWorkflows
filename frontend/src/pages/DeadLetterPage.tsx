import { Link } from "react-router";
import { toApiError } from "../api/client";
import { useDeadLetterQuery } from "../api/queries";
import { errorSummary, timeText } from "./runFormat";

/** Unhandled failures in failed Runs that no Replay has been made of. */
export function DeadLetterPage() {
  const deadLetter = useDeadLetterQuery();
  const items = deadLetter.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <section>
      <h1>Dead letter</h1>
      <p>Failed Steps in failed Runs that have not been replayed.</p>

      {deadLetter.error && (
        <p role="alert">{toApiError(deadLetter.error).title}</p>
      )}

      {deadLetter.isSuccess && items.length === 0 && (
        <p>Nothing is waiting in the dead-letter queue.</p>
      )}

      {items.length > 0 && (
        <table className="run-table">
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
                <td>{item.workflow_name}</td>
                <td>
                  {item.node_key}{" "}
                  <span className="muted">({item.node_type})</span>
                </td>
                <td>{errorSummary(item.error)}</td>
                <td>{timeText(item.failed_at)}</td>
                <td>
                  <Link to={`/runs/${item.run_id}`}>View run</Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {deadLetter.hasNextPage && (
        <button
          type="button"
          className="secondary"
          onClick={() => void deadLetter.fetchNextPage()}
          disabled={deadLetter.isFetchingNextPage}
        >
          Load more
        </button>
      )}
    </section>
  );
}
