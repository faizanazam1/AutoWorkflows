/**
 * The form of one Credential, generated from the kind's field list (GET /credential-kinds), so a
 * kind the server adds (SMTP) needs no frontend change. A secret field is a password input and is
 * never filled in: a saved secret is never read back, so editing one replaces it as a whole.
 */
import { Check, KeyRound, Lock } from "lucide-react";
import { type FormEvent, useId, useState } from "react";
import { ApiError, toApiError } from "../api/client";
import type {
  CredentialKind,
  CredentialKindField,
  CredentialSummary,
} from "../api/credentials";
import { ErrorNote } from "../components/page";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Input, Label, Textarea } from "../components/ui/input";
import { NativeSelect } from "../components/ui/native-select";

export interface CredentialFormProps {
  kinds: readonly CredentialKind[];
  /** The kinds offered when creating. Empty or absent: all of them. */
  allowedKinds?: readonly string[];
  /** Set when editing: the kind is fixed and the secret is shown as set. */
  credential?: CredentialSummary;
  pending: boolean;
  error: unknown;
  submitLabel?: string;
  onCancel?: () => void;
  /** `secret` is omitted when an edit keeps the stored secret. */
  onSubmit: (value: {
    name: string;
    kind: string;
    secret?: Record<string, unknown>;
  }) => void;
}

type Values = Record<string, string | boolean>;

function coerce(field: CredentialKindField, raw: string | boolean): unknown {
  if (field.type === "boolean") return raw === true;
  if (field.type === "integer" || field.type === "number") {
    return raw === "" ? undefined : Number(raw);
  }
  return raw;
}

function secretFrom(
  kind: CredentialKind,
  values: Values,
): Record<string, unknown> {
  const secret: Record<string, unknown> = {};
  for (const field of kind.fields) {
    const raw = values[field.name];
    if (raw === undefined || (raw === "" && !field.required)) continue;
    const value = coerce(field, raw);
    if (value !== undefined) secret[field.name] = value;
  }
  return secret;
}

/** Messages of a refused secret, by field name (`/secret/token` is for `token`). */
function fieldErrors(error: unknown): Record<string, string> {
  if (!(error instanceof ApiError)) return {};
  const byField: Record<string, string> = {};
  for (const issue of error.errors) {
    const name = /^\/secret\/(.+)$/.exec(issue.path)?.[1];
    if (name) byField[name] = issue.message;
  }
  return byField;
}

export function CredentialForm({
  kinds,
  allowedKinds,
  credential,
  pending,
  error,
  submitLabel,
  onCancel,
  onSubmit,
}: CredentialFormProps) {
  const id = useId();
  const editing = credential !== undefined;
  const offered = editing
    ? kinds.filter((kind) => kind.kind === credential.kind)
    : kinds.filter(
        (kind) =>
          allowedKinds === undefined ||
          allowedKinds.length === 0 ||
          allowedKinds.includes(kind.kind),
      );
  const [kindName, setKindName] = useState(offered[0]?.kind ?? "");
  const [name, setName] = useState(credential?.name ?? "");
  const [values, setValues] = useState<Values>({});
  const [replacing, setReplacing] = useState(!editing);

  const kind = offered.find((candidate) => candidate.kind === kindName);
  const showFields = kind !== undefined && replacing;
  const problems = fieldErrors(error);
  const general =
    error === null || error === undefined ? null : toApiError(error);

  const missing =
    showFields &&
    kind.fields.some(
      (field) =>
        field.required &&
        field.type !== "boolean" &&
        (values[field.name] ?? "") === "",
    );
  const unchanged = editing && !replacing && name.trim() === credential.name;
  const disabled =
    pending || kind === undefined || name.trim() === "" || missing || unchanged;

  function submit(event: FormEvent) {
    event.preventDefault();
    if (kind === undefined || disabled) return;
    onSubmit({
      name: name.trim(),
      kind: kind.kind,
      ...(showFields ? { secret: secretFrom(kind, values) } : {}),
    });
  }

  function change(field: CredentialKindField, value: string | boolean) {
    setValues((current) => ({ ...current, [field.name]: value }));
  }

  return (
    <form className="grid gap-4" onSubmit={submit} noValidate>
      {general !== null && (
        <ErrorNote>
          {Object.keys(problems).length > 0
            ? "The secret was refused. Check the fields below."
            : general.title}
        </ErrorNote>
      )}

      <div className="grid gap-1.5">
        <Label htmlFor={`${id}-name`}>Name</Label>
        <Input
          id={`${id}-name`}
          value={name}
          maxLength={100}
          autoFocus
          placeholder="For example: Slack bot token"
          onChange={(event) => setName(event.target.value)}
        />
      </div>

      <div className="grid gap-1.5">
        <Label htmlFor={`${id}-kind`}>Kind</Label>
        {editing || offered.length <= 1 ? (
          <p
            id={`${id}-kind`}
            className="flex h-8 items-center gap-2 rounded-md border border-input bg-muted/40 px-3 text-sm"
          >
            <KeyRound className="size-3.5 text-muted-foreground" />
            {kind?.label ?? credential?.kind}
          </p>
        ) : (
          <NativeSelect
            id={`${id}-kind`}
            value={kindName}
            onChange={(event) => {
              setKindName(event.target.value);
              setValues({});
            }}
          >
            {offered.map((candidate) => (
              <option key={candidate.kind} value={candidate.kind}>
                {candidate.label}
              </option>
            ))}
          </NativeSelect>
        )}
      </div>

      {editing && !replacing && (
        <div className="flex items-center justify-between gap-3 rounded-lg border border-border bg-muted/30 px-3 py-2.5">
          <span className="flex items-center gap-2 text-sm">
            <Lock className="size-4 text-muted-foreground" />
            Secret
            <Badge variant="success">
              <Check /> Set
            </Badge>
          </span>
          <Button
            variant="outline"
            size="sm"
            onClick={() => setReplacing(true)}
          >
            Replace secret
          </Button>
        </div>
      )}

      {showFields && (
        <fieldset className="grid gap-3 rounded-lg border border-border p-3">
          <legend className="px-1 text-xs font-medium text-muted-foreground">
            {editing ? "New secret (replaces the saved one)" : "Secret"}
          </legend>
          {kind.fields.map((field) => (
            <SecretField
              key={`${kind.kind}-${field.name}`}
              id={`${id}-${field.name}`}
              field={field}
              value={values[field.name]}
              message={problems[field.name]}
              onChange={(value) => change(field, value)}
            />
          ))}
          {editing && (
            <p className="text-xs text-muted-foreground">
              A saved secret is never shown again, so fill in every field of the
              new one. Leave this alone to keep the saved secret.
            </p>
          )}
          {editing && (
            <Button
              variant="ghost"
              size="sm"
              className="justify-self-start"
              onClick={() => {
                setReplacing(false);
                setValues({});
              }}
            >
              Keep the saved secret
            </Button>
          )}
        </fieldset>
      )}

      <div className="flex justify-end gap-2 pt-1">
        {onCancel && (
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        )}
        <Button type="submit" disabled={disabled}>
          {pending
            ? "Saving..."
            : (submitLabel ?? (editing ? "Save" : "Create"))}
        </Button>
      </div>
    </form>
  );
}

function SecretField({
  id,
  field,
  value,
  message,
  onChange,
}: {
  id: string;
  field: CredentialKindField;
  value: string | boolean | undefined;
  message: string | undefined;
  onChange: (value: string | boolean) => void;
}) {
  const label = field.required ? field.label : `${field.label} (optional)`;
  return (
    <div className="grid gap-1.5">
      {field.type === "boolean" ? (
        <label className="flex items-center gap-2 text-sm" htmlFor={id}>
          <input
            id={id}
            type="checkbox"
            checked={value === true}
            onChange={(event) => onChange(event.target.checked)}
          />
          {label}
        </label>
      ) : (
        <>
          <Label htmlFor={id}>{label}</Label>
          {field.choices.length > 0 ? (
            <NativeSelect
              id={id}
              value={typeof value === "string" ? value : ""}
              onChange={(event) => onChange(event.target.value)}
            >
              <option value="">Choose...</option>
              {field.choices.map((choice) => (
                <option key={choice} value={choice}>
                  {choice}
                </option>
              ))}
            </NativeSelect>
          ) : field.multiline ? (
            <Textarea
              id={id}
              rows={6}
              autoComplete="off"
              spellCheck={false}
              aria-invalid={message ? true : undefined}
              className="font-mono text-xs"
              value={typeof value === "string" ? value : ""}
              onChange={(event) => onChange(event.target.value)}
            />
          ) : (
            <Input
              id={id}
              type={
                field.secret
                  ? "password"
                  : field.type === "integer" || field.type === "number"
                    ? "number"
                    : "text"
              }
              autoComplete="off"
              spellCheck={false}
              aria-invalid={message ? true : undefined}
              value={typeof value === "string" ? value : ""}
              onChange={(event) => onChange(event.target.value)}
            />
          )}
        </>
      )}
      {message && (
        <p role="alert" className="text-xs text-danger">
          {message}
        </p>
      )}
    </div>
  );
}
