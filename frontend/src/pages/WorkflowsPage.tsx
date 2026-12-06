import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { toApiError } from "../api/client";
import {
  useArchiveWorkflow,
  useCreateWorkflow,
  useToggleWorkflow,
  useWorkflowsQuery,
} from "../api/queries";
import type { Workflow } from "../api/types";

export function WorkflowsPage() {
  const workflows = useWorkflowsQuery();
  const create = useCreateWorkflow();
  const toggle = useToggleWorkflow();
  const archive = useArchiveWorkflow();
  const [name, setName] = useState("");

  const items = workflows.data?.pages.flatMap((page) => page.items) ?? [];
  // Whichever request failed most recently. Each mutation clears its own error when it runs again.
  const failure = [
    workflows.error,
    create.error,
    toggle.error,
    archive.error,
  ].find((error) => error !== null);

  function submit(event: FormEvent) {
    event.preventDefault();
    create.mutate(name.trim(), { onSuccess: () => setName("") });
  }

  function archiveAfterConfirm(workflow: Workflow) {
    const confirmed = window.confirm(
      `Archive "${workflow.name}"? It will be disabled and hidden from this list.`,
    );
    if (confirmed) archive.mutate(workflow);
  }

  return (
    <section>
      <h1>Workflows</h1>

      <form className="inline-form" onSubmit={submit}>
        <label>
          Workflow name
          <input
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={100}
          />
        </label>
        <button type="submit" disabled={name.trim() === "" || create.isPending}>
          Create workflow
        </button>
      </form>

      {failure && <p role="alert">{toApiError(failure).title}</p>}

      {workflows.isSuccess && items.length === 0 && <p>No workflows yet.</p>}

      {items.length > 0 && (
        <ul className="workflow-list">
          {items.map((workflow) => (
            <li key={workflow.id}>
              <span className="workflow-name">{workflow.name}</span>
              <span className="workflow-status">
                {workflow.enabled ? "Enabled" : "Disabled"}
              </span>
              <button
                type="button"
                aria-label={`${workflow.enabled ? "Disable" : "Enable"} ${workflow.name}`}
                onClick={() => toggle.mutate(workflow)}
              >
                {workflow.enabled ? "Disable" : "Enable"}
              </button>
              <Link
                to={`/workflows/${workflow.id}/edit`}
                aria-label={`Edit ${workflow.name}`}
              >
                Edit
              </Link>
              <button
                type="button"
                aria-label={`Archive ${workflow.name}`}
                onClick={() => archiveAfterConfirm(workflow)}
              >
                Archive
              </button>
            </li>
          ))}
        </ul>
      )}

      {workflows.hasNextPage && (
        <button
          type="button"
          className="secondary"
          onClick={() => void workflows.fetchNextPage()}
          disabled={workflows.isFetchingNextPage}
        >
          Load more
        </button>
      )}
    </section>
  );
}
