import { KeyRound, Pencil, Plus, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { toApiError } from "../api/client";
import { type CredentialSummary, getCredential } from "../api/credentials";
import {
  useCredentialKindsQuery,
  useCredentialsQuery,
  useDeleteCredential,
} from "../api/queries/credentials";
import {
  DataTable,
  ErrorNote,
  LoadingNote,
  Page,
  PageHeader,
} from "../components/page";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "../components/ui/dialog";
import { EmptyState } from "../components/ui/empty-state";
import { toast } from "../components/ui/toast";
import { CredentialDialog } from "../credentials/CredentialDialog";

interface PendingDelete {
  credential: CredentialSummary;
  usedBy: { workflow_id: string; name: string }[];
}

function formatWhen(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function CredentialsPage() {
  const credentials = useCredentialsQuery();
  const kinds = useCredentialKindsQuery();
  const remove = useDeleteCredential();
  const [creating, setCreating] = useState(false);
  const [editing, setEditing] = useState<CredentialSummary | null>(null);
  const [pendingDelete, setPendingDelete] = useState<PendingDelete | null>(
    null,
  );
  const [problem, setProblem] = useState<string | null>(null);

  /** The non-secret detail, with a lead-in where the bare value would not say what it is. */
  const detailText = (credential: CredentialSummary) =>
    credential.kind === "google_service_account"
      ? `Share sheets with ${credential.display_value}`
      : credential.display_value;

  const kindLabel = (kind: string) =>
    kinds.data?.find((candidate) => candidate.kind === kind)?.label ?? kind;
  const items = credentials.data?.items ?? [];

  /** Looks up what uses the Credential first, so the confirmation can name it. */
  async function askDelete(credential: CredentialSummary) {
    setProblem(null);
    try {
      const detail = await getCredential(credential.id);
      setPendingDelete({ credential, usedBy: detail.used_by });
    } catch (error) {
      setProblem(toApiError(error).title);
    }
  }

  function confirmDelete() {
    if (!pendingDelete) return;
    const { credential, usedBy } = pendingDelete;
    remove.mutate(
      { id: credential.id, confirm: usedBy.length > 0 },
      {
        onSuccess: () => {
          toast.success(`Deleted ${credential.name}.`);
          setPendingDelete(null);
        },
        onError: (error) => {
          setPendingDelete(null);
          setProblem(toApiError(error).title);
        },
      },
    );
  }

  return (
    <Page>
      <PageHeader
        title="Credentials"
        description="Secrets your workflows use to call other services. A saved secret is never shown again."
        actions={
          <Button onClick={() => setCreating(true)}>
            <Plus /> New credential
          </Button>
        }
      />
      {problem && <ErrorNote>{problem}</ErrorNote>}
      {credentials.isPending && (
        <LoadingNote>Loading credentials...</LoadingNote>
      )}
      {credentials.isError && (
        <ErrorNote>Could not load credentials.</ErrorNote>
      )}
      {credentials.isSuccess && items.length === 0 && (
        <EmptyState
          icon={KeyRound}
          title="No credentials yet"
          description="Create one for an API token, a login, a Discord webhook or an SMTP server, then pick it in a node."
          action={
            <Button onClick={() => setCreating(true)}>
              <Plus /> New credential
            </Button>
          }
        />
      )}
      {items.length > 0 && (
        <DataTable aria-label="Credentials">
          <thead>
            <tr>
              <th>Name</th>
              <th>Kind</th>
              <th>Secret</th>
              <th>Last updated</th>
              <th className="w-24" />
            </tr>
          </thead>
          <tbody>
            {items.map((credential) => (
              <tr key={credential.id}>
                <td>
                  <div className="font-medium">{credential.name}</div>
                  {credential.display_value && (
                    <div className="text-xs text-muted-foreground">
                      {detailText(credential)}
                    </div>
                  )}
                </td>
                <td>
                  <Badge>{kindLabel(credential.kind)}</Badge>
                </td>
                <td className="text-muted-foreground">Saved, hidden</td>
                <td className="text-muted-foreground">
                  {formatWhen(credential.updated_at)}
                </td>
                <td>
                  <div className="flex justify-end gap-1">
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Edit ${credential.name}`}
                      onClick={() => setEditing(credential)}
                    >
                      <Pencil />
                    </Button>
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label={`Delete ${credential.name}`}
                      onClick={() => void askDelete(credential)}
                    >
                      <Trash2 />
                    </Button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
        </DataTable>
      )}

      {creating && (
        <CredentialDialog
          open
          onOpenChange={(open) => !open && setCreating(false)}
        />
      )}
      {editing && (
        <CredentialDialog
          open
          credential={editing}
          onOpenChange={(open) => !open && setEditing(null)}
        />
      )}

      <Dialog
        open={pendingDelete !== null}
        onOpenChange={(open) => !open && setPendingDelete(null)}
      >
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Delete {pendingDelete?.credential.name}?</DialogTitle>
            <DialogDescription>
              {pendingDelete && pendingDelete.usedBy.length > 0
                ? "Workflows that use it will fail until you pick another credential."
                : "No workflow uses it. This cannot be undone."}
            </DialogDescription>
          </DialogHeader>
          {pendingDelete && pendingDelete.usedBy.length > 0 && (
            <div>
              <p className="mb-1.5 text-sm font-medium">Used by</p>
              <ul
                aria-label="Used by"
                className="grid gap-1 rounded-lg border border-border bg-muted/30 p-2 text-sm"
              >
                {pendingDelete.usedBy.map((use) => (
                  <li key={use.workflow_id}>
                    <Link
                      className="text-brand hover:underline"
                      to={`/workflows/${use.workflow_id}/edit`}
                    >
                      {use.name}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
          <DialogFooter>
            <Button variant="ghost" onClick={() => setPendingDelete(null)}>
              Cancel
            </Button>
            <Button
              variant="destructive"
              disabled={remove.isPending}
              onClick={confirmDelete}
            >
              Delete credential
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Page>
  );
}
