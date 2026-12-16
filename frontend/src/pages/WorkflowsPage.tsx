/**
 * The Workflows page (home). Ticket 07 replaces this file's body with the dashboard. Until then
 * it keeps what the old page did: create (by name), list, enable or disable, open and archive.
 */
import { Archive, Pencil, Plus, Workflow as WorkflowIcon } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Link } from "react-router";
import { toApiError } from "../api/client";
import {
  useArchiveWorkflow,
  useCreateWorkflow,
  useToggleWorkflow,
  useWorkflowsQuery,
} from "../api/queries/workflows";
import type { Workflow } from "../api/types";
import { ErrorNote, LoadingNote, Page, PageHeader } from "../components/page";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { EmptyState } from "../components/ui/empty-state";
import { Input, Label } from "../components/ui/input";
import { Switch } from "../components/ui/switch";
import { Hint } from "../components/ui/tooltip";
import { timeText } from "./runFormat";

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
    <Page>
      <PageHeader
        title="Workflows"
        description="Everything your automations do starts here."
      />

      <form className="mb-6 flex items-end gap-3" onSubmit={submit}>
        <div className="flex w-72 flex-col gap-1.5">
          <Label htmlFor="new-workflow-name">Workflow name</Label>
          <Input
            id="new-workflow-name"
            value={name}
            onChange={(event) => setName(event.target.value)}
            maxLength={100}
          />
        </div>
        <Button type="submit" disabled={name.trim() === "" || create.isPending}>
          <Plus /> Create workflow
        </Button>
      </form>

      {failure && <ErrorNote>{toApiError(failure).title}</ErrorNote>}
      {workflows.isPending && <LoadingNote>Loading workflows…</LoadingNote>}

      {workflows.isSuccess && items.length === 0 && (
        <EmptyState
          icon={WorkflowIcon}
          title="No workflows yet."
          description="Create your first workflow to start automating."
        />
      )}

      {items.length > 0 && (
        <ul className="divide-y divide-border overflow-hidden rounded-xl border border-border bg-card">
          {items.map((workflow) => (
            <li
              key={workflow.id}
              className="flex items-center gap-4 px-4 py-3 transition-colors hover:bg-accent/40"
            >
              <div className="min-w-0 flex-1">
                <Link
                  to={`/workflows/${workflow.id}/edit`}
                  className="truncate font-medium hover:underline"
                >
                  {workflow.name}
                </Link>
                <p className="text-xs text-muted-foreground">
                  Updated {timeText(workflow.updated_at)}
                </p>
              </div>
              <Badge variant={workflow.enabled ? "success" : "default"}>
                {workflow.enabled ? "Enabled" : "Disabled"}
              </Badge>
              <Switch
                checked={workflow.enabled}
                aria-label={`${workflow.enabled ? "Disable" : "Enable"} ${workflow.name}`}
                onCheckedChange={() => toggle.mutate(workflow)}
              />
              <Hint label="Edit">
                <Button variant="ghost" size="icon-sm" asChild>
                  <Link
                    to={`/workflows/${workflow.id}/edit`}
                    aria-label={`Edit ${workflow.name}`}
                  >
                    <Pencil />
                  </Link>
                </Button>
              </Hint>
              <Hint label="Archive">
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label={`Archive ${workflow.name}`}
                  onClick={() => archiveAfterConfirm(workflow)}
                >
                  <Archive />
                </Button>
              </Hint>
            </li>
          ))}
        </ul>
      )}

      {workflows.hasNextPage && (
        <Button
          variant="outline"
          className="mt-4"
          onClick={() => void workflows.fetchNextPage()}
          disabled={workflows.isFetchingNextPage}
        >
          Load more
        </Button>
      )}
    </Page>
  );
}
