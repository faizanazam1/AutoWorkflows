import { Plus } from "lucide-react";
import { useState } from "react";
import { useCredentialsQuery } from "../api/queries/credentials";
import { Button } from "../components/ui/button";
import { NativeSelect } from "../components/ui/native-select";
import { CredentialDialog } from "./CredentialDialog";

export interface CredentialSelectProps {
  id: string;
  /** The chosen Credential id, or undefined for none. */
  value: string | undefined;
  /** The kinds this field accepts. Empty: any kind. */
  kinds: readonly string[];
  onChange: (id: string | undefined) => void;
  disabled?: boolean;
  onBlur?: () => void;
  onFocus?: () => void;
}

/**
 * Picks a Credential of a compatible kind. "Create new" opens the Credential dialog on top of
 * whatever is open (the Node panel stays as it is), then selects what was saved.
 */
export function CredentialSelect({
  id,
  value,
  kinds,
  onChange,
  disabled = false,
  onBlur,
  onFocus,
}: CredentialSelectProps) {
  const query = useCredentialsQuery();
  const [creating, setCreating] = useState(false);
  const options = (query.data?.items ?? []).filter(
    (credential) => kinds.length === 0 || kinds.includes(credential.kind),
  );

  return (
    <div className="grid gap-1.5">
      <div className="flex items-center gap-2">
        <div className="min-w-0 flex-1">
          <NativeSelect
            id={id}
            value={value ?? ""}
            disabled={disabled || query.isPending}
            onChange={(event) =>
              onChange(
                event.target.value === "" ? undefined : event.target.value,
              )
            }
            onBlur={onBlur}
            onFocus={onFocus}
          >
            <option value="">No credential</option>
            {/* A saved id the list does not hold (still loading, or deleted) stays visible. */}
            {value !== undefined &&
              !options.some((option) => option.id === value) && (
                <option value={value}>
                  {query.isPending ? "Loading..." : "Unknown credential"}
                </option>
              )}
            {options.map((credential) => (
              <option key={credential.id} value={credential.id}>
                {credential.name} ({credential.kind})
              </option>
            ))}
          </NativeSelect>
        </div>
        <Button
          variant="outline"
          size="sm"
          className="h-8 shrink-0"
          disabled={disabled}
          onClick={() => setCreating(true)}
        >
          <Plus /> Create new
        </Button>
      </div>
      {query.isError && (
        <p role="alert" className="text-xs text-danger">
          Could not load credentials.
        </p>
      )}
      {query.isSuccess && options.length === 0 && (
        <p className="text-xs text-muted-foreground">
          No credential of kind {kinds.join(" or ")} yet. Create one here.
        </p>
      )}
      {creating && (
        <CredentialDialog
          open
          allowedKinds={kinds}
          onOpenChange={(open) => !open && setCreating(false)}
          onSaved={(saved) => onChange(saved.id)}
        />
      )}
    </div>
  );
}
