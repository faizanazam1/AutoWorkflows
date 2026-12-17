import type { CredentialSummary } from "../api/credentials";
import {
  useCreateCredential,
  useCredentialKindsQuery,
  useUpdateCredential,
} from "../api/queries/credentials";
import { ErrorNote, LoadingNote } from "../components/page";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "../components/ui/dialog";
import { toast } from "../components/ui/toast";
import { CredentialForm } from "./CredentialForm";

/**
 * Creates (or, with `credential`, edits) a Credential in a dialog. Used by the Credentials page and
 * by the Node panel's picker ("Create new"), which stays open behind it: `onSaved` gets the new
 * Credential so the picker can select it.
 */
export function CredentialDialog({
  open,
  onOpenChange,
  credential,
  allowedKinds,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  credential?: CredentialSummary;
  allowedKinds?: readonly string[];
  onSaved?: (credential: CredentialSummary) => void;
}) {
  const kinds = useCredentialKindsQuery();
  const create = useCreateCredential();
  const update = useUpdateCredential();
  const editing = credential !== undefined;
  const mutation = editing ? update : create;

  function close(next: boolean) {
    if (!next) {
      create.reset();
      update.reset();
    }
    onOpenChange(next);
  }

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent aria-describedby="credential-dialog-description">
        <DialogHeader>
          <DialogTitle>
            {editing ? `Edit ${credential.name}` : "New credential"}
          </DialogTitle>
          <DialogDescription id="credential-dialog-description">
            {editing
              ? "Rename it, or replace its secret. A saved secret is never shown."
              : "The secret is stored encrypted and is never shown again."}
          </DialogDescription>
        </DialogHeader>
        {kinds.isPending && (
          <LoadingNote>Loading credential kinds...</LoadingNote>
        )}
        {kinds.isError && (
          <ErrorNote>Could not load the credential kinds.</ErrorNote>
        )}
        {kinds.isSuccess && (
          <CredentialForm
            kinds={kinds.data}
            allowedKinds={allowedKinds}
            credential={credential}
            pending={mutation.isPending}
            error={mutation.error}
            onCancel={() => close(false)}
            onSubmit={(value) => {
              if (credential) {
                update.mutate(
                  {
                    id: credential.id,
                    name: value.name,
                    ...(value.secret ? { secret: value.secret } : {}),
                  },
                  {
                    onSuccess: (saved) => {
                      toast.success(`Saved ${saved.name}.`);
                      onSaved?.(saved);
                      close(false);
                    },
                  },
                );
              } else {
                create.mutate(
                  {
                    name: value.name,
                    kind: value.kind,
                    secret: value.secret ?? {},
                  },
                  {
                    onSuccess: (saved) => {
                      toast.success(`Created ${saved.name}.`);
                      onSaved?.(saved);
                      close(false);
                    },
                  },
                );
              }
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}
