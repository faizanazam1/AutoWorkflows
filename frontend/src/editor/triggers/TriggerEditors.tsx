/**
 * The editors of the three stored Trigger kinds, shown in a dialog from a Trigger card or from
 * "Add trigger". Each one saves through the Trigger API and shows the server's message when it
 * refuses a config (an invalid or too-frequent schedule, a bad poll request).
 */
import { Check, Copy, RefreshCw, Trash2 } from "lucide-react";
import {
  type FormEvent,
  type ReactNode,
  useId,
  useMemo,
  useState,
} from "react";
import { ApiError, toApiError } from "../../api/client";
import {
  useCreateTrigger,
  useDeleteTrigger,
  useRotateTrigger,
  useUpdateTrigger,
} from "../../api/queries/triggers";
import type { Trigger, TriggerKind } from "../../api/triggers";
import { ErrorNote } from "../../components/page";
import { Button } from "../../components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "../../components/ui/dialog";
import { Input, Label, Textarea } from "../../components/ui/input";
import { NativeSelect } from "../../components/ui/native-select";
import { Switch } from "../../components/ui/switch";
import { toast } from "../../components/ui/toast";
import { CredentialSelect } from "../../credentials/CredentialSelect";
import { triggerVisualFor } from "../nodeVisuals";
import {
  CronParseError,
  describeCron,
  isKnownTimezone,
  nextFires,
  parseCron,
} from "./cron";
import { maskedWebhookUrl } from "./summaries";

const TITLES: Record<TriggerKind, string> = {
  webhook: "Webhook",
  cron: "Schedule",
  poll: "Polling",
};
const DESCRIPTIONS: Record<TriggerKind, string> = {
  webhook: "Start a run when another service calls a URL.",
  cron: "Start a run on a schedule.",
  poll: "Check a URL on an interval and start a run for each new item.",
};
const VISUAL_KIND: Record<TriggerKind, string> = {
  webhook: "webhook",
  cron: "schedule",
  poll: "polling",
};

/** The server's messages for a refused config, by config path, plus a general line. */
function problemsOf(error: unknown): {
  general: string | null;
  byPath: Record<string, string>;
} {
  if (error === null || error === undefined)
    return { general: null, byPath: {} };
  const problem = toApiError(error);
  const byPath: Record<string, string> = {};
  if (problem instanceof ApiError) {
    for (const issue of problem.errors) {
      if (issue.path && byPath[issue.path] === undefined)
        byPath[issue.path] = issue.message;
    }
  }
  return {
    general:
      Object.keys(byPath).length > 0 ? null : (problem.detail ?? problem.title),
    byPath,
  };
}

function FieldMessage({ message }: { message: string | undefined }) {
  if (!message) return null;
  return (
    <p role="alert" className="text-xs text-danger">
      {message}
    </p>
  );
}

function Field({
  label,
  htmlFor,
  hint,
  message,
  children,
}: {
  label: string;
  htmlFor: string;
  hint?: ReactNode;
  message?: string;
  children: ReactNode;
}) {
  return (
    <div className="grid content-start gap-1.5">
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
      {hint && <div className="text-xs text-muted-foreground">{hint}</div>}
      <FieldMessage message={message} />
    </div>
  );
}

export function TriggerDialog({
  workflowId,
  kind,
  trigger,
  open,
  onOpenChange,
}: {
  workflowId: string;
  /** The kind to create. Ignored when `trigger` is given. */
  kind: TriggerKind;
  /** Set to edit an existing Trigger. */
  trigger?: Trigger;
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const actual: TriggerKind = trigger?.kind ?? kind;
  const visual = triggerVisualFor(VISUAL_KIND[actual]);
  const Icon = visual.icon;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="max-w-xl"
        aria-describedby="trigger-dialog-description"
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2.5">
            <span
              className="flex size-8 items-center justify-center rounded-lg"
              style={{
                color: visual.color,
                backgroundColor: `color-mix(in oklab, ${visual.color} 16%, transparent)`,
              }}
            >
              <Icon className="size-4" aria-hidden />
            </span>
            {trigger
              ? `Edit ${TITLES[actual].toLowerCase()} trigger`
              : `New ${TITLES[actual].toLowerCase()} trigger`}
          </DialogTitle>
          <DialogDescription id="trigger-dialog-description">
            {DESCRIPTIONS[actual]}
          </DialogDescription>
        </DialogHeader>
        {actual === "webhook" && (
          <WebhookEditor
            workflowId={workflowId}
            trigger={trigger}
            onClose={() => onOpenChange(false)}
          />
        )}
        {actual === "cron" && (
          <ScheduleEditor
            workflowId={workflowId}
            trigger={trigger}
            onClose={() => onOpenChange(false)}
          />
        )}
        {actual === "poll" && (
          <PollEditor
            workflowId={workflowId}
            trigger={trigger}
            onClose={() => onOpenChange(false)}
          />
        )}
      </DialogContent>
    </Dialog>
  );
}

interface EditorProps {
  workflowId: string;
  trigger?: Trigger;
  onClose: () => void;
}

/** The Delete button and its confirmation, for an existing Trigger. */
function DeleteControl({
  workflowId,
  trigger,
  onDeleted,
}: {
  workflowId: string;
  trigger: Trigger;
  onDeleted: () => void;
}) {
  const remove = useDeleteTrigger(workflowId);
  const [confirming, setConfirming] = useState(false);
  if (!confirming) {
    return (
      <Button
        variant="ghost"
        className="mr-auto text-danger"
        onClick={() => setConfirming(true)}
      >
        <Trash2 /> Delete
      </Button>
    );
  }
  return (
    <div className="mr-auto flex items-center gap-2 text-sm">
      <span>Delete this trigger?</span>
      <Button
        variant="destructive"
        size="sm"
        disabled={remove.isPending}
        onClick={() =>
          remove.mutate(trigger.id, {
            onSuccess: () => {
              toast.success("Trigger deleted.");
              onDeleted();
            },
          })
        }
      >
        Yes, delete
      </Button>
      <Button variant="ghost" size="sm" onClick={() => setConfirming(false)}>
        Keep
      </Button>
      {remove.isError && (
        <span className="text-danger">{toApiError(remove.error).title}</span>
      )}
    </div>
  );
}

// ---- webhook ---------------------------------------------------------------------------------

function WebhookEditor({ workflowId, trigger, onClose }: EditorProps) {
  const id = useId();
  const create = useCreateTrigger(workflowId);
  const update = useUpdateTrigger(workflowId);
  const rotate = useRotateTrigger(workflowId);
  const config = trigger?.config ?? {};
  const [header, setHeader] = useState(
    typeof config.idempotency_header === "string"
      ? config.idempotency_header
      : "",
  );
  const [dedupe, setDedupe] = useState(config.dedupe_on_body === true);
  // The Trigger whose URL (token included) may be shown: the one just created or rotated.
  const [fresh, setFresh] = useState<Trigger | null>(null);
  const [copied, setCopied] = useState(false);
  const shown = fresh ?? trigger ?? null;
  const mutation = trigger ? update : create;
  const { general, byPath } = problemsOf(mutation.error ?? rotate.error);

  function submit(event: FormEvent) {
    event.preventDefault();
    const next: Record<string, unknown> = { ...config, dedupe_on_body: dedupe };
    if (header.trim() === "") delete next.idempotency_header;
    else next.idempotency_header = header.trim();
    if (trigger) {
      update.mutate(
        { id: trigger.id, config: next },
        { onSuccess: () => onClose() },
      );
    } else {
      create.mutate(
        { kind: "webhook", config: next },
        { onSuccess: (created) => setFresh(created) },
      );
    }
  }

  async function copy(url: string) {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error("Could not copy to the clipboard.");
    }
  }

  const reveal = fresh !== null && fresh.url !== null;

  return (
    <form className="grid gap-4" onSubmit={submit} noValidate>
      {general && <ErrorNote>{general}</ErrorNote>}

      {shown?.url && (
        <div className="grid gap-1.5">
          <Label htmlFor={`${id}-url`}>Webhook URL</Label>
          <div className="flex gap-2">
            <Input
              id={`${id}-url`}
              readOnly
              className="font-mono text-xs"
              value={reveal ? (fresh?.url ?? "") : maskedWebhookUrl(shown.url)}
            />
            <Button
              variant="outline"
              disabled={!reveal}
              aria-label="Copy webhook URL"
              onClick={() => fresh?.url && void copy(fresh.url)}
            >
              {copied ? <Check /> : <Copy />}
              {copied ? "Copied" : "Copy"}
            </Button>
          </div>
          <p className="text-xs text-muted-foreground">
            {reveal
              ? "This is the only time the token is shown. Copy the URL now; rotate the token to get a new one."
              : "The token is shown only when a trigger is created or rotated. Rotate it to get a new URL."}
          </p>
        </div>
      )}

      {fresh === null && (
        <>
          <Field
            label="Idempotency header (optional)"
            htmlFor={`${id}-header`}
            message={byPath["config/idempotency_header"]}
            hint="A header whose value identifies a delivery, such as X-GitHub-Delivery. Repeats with the same value start one run."
          >
            <Input
              id={`${id}-header`}
              value={header}
              placeholder="X-GitHub-Delivery"
              onChange={(event) => setHeader(event.target.value)}
            />
          </Field>
          <div className="flex items-center justify-between gap-3 rounded-md border border-border bg-muted/20 px-3 py-2">
            <div>
              <Label
                htmlFor={`${id}-dedupe`}
                className="text-sm text-foreground"
              >
                Treat identical bodies as the same delivery
              </Label>
            </div>
            <Switch
              id={`${id}-dedupe`}
              checked={dedupe}
              onCheckedChange={setDedupe}
            />
          </div>
        </>
      )}

      <DialogFooter>
        {trigger && (
          <DeleteControl
            workflowId={workflowId}
            trigger={trigger}
            onDeleted={onClose}
          />
        )}
        {trigger && !reveal && (
          <Button
            variant="outline"
            disabled={rotate.isPending}
            onClick={() =>
              rotate.mutate(trigger.id, {
                onSuccess: (rotated) => setFresh(rotated),
              })
            }
          >
            <RefreshCw /> Rotate token
          </Button>
        )}
        {reveal ? (
          <Button onClick={onClose}>Done</Button>
        ) : (
          <>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={mutation.isPending}>
              {trigger ? "Save" : "Create webhook"}
            </Button>
          </>
        )}
      </DialogFooter>
    </form>
  );
}

// ---- schedule --------------------------------------------------------------------------------

function browserZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
  } catch {
    return "UTC";
  }
}

function knownZones(): string[] {
  const supported = (
    Intl as unknown as { supportedValuesOf?: (key: string) => string[] }
  ).supportedValuesOf;
  return supported ? supported("timeZone") : ["UTC"];
}

function ScheduleEditor({ workflowId, trigger, onClose }: EditorProps) {
  const id = useId();
  const create = useCreateTrigger(workflowId);
  const update = useUpdateTrigger(workflowId);
  const config = trigger?.config ?? {};
  const [expression, setExpression] = useState(
    typeof config.expression === "string" ? config.expression : "0 9 * * *",
  );
  const [timezone, setTimezone] = useState(
    typeof config.timezone === "string" ? config.timezone : browserZone(),
  );
  const mutation = trigger ? update : create;
  const { general, byPath } = problemsOf(mutation.error);
  const zones = useMemo(knownZones, []);

  const preview = useMemo(() => {
    try {
      const parsed = parseCron(expression);
      if (!isKnownTimezone(timezone)) {
        return {
          error: `${timezone || "The timezone"} is not a timezone the browser knows.`,
        };
      }
      return {
        words: describeCron(parsed),
        fires: nextFires(parsed, timezone, new Date(), 5),
      };
    } catch (error) {
      return {
        error:
          error instanceof CronParseError
            ? error.message
            : "Not a valid expression.",
      };
    }
  }, [expression, timezone]);

  function submit(event: FormEvent) {
    event.preventDefault();
    const next = {
      ...config,
      expression: expression.trim(),
      timezone: timezone.trim(),
    };
    if (trigger) {
      update.mutate(
        { id: trigger.id, config: next },
        { onSuccess: () => onClose() },
      );
    } else {
      create.mutate(
        { kind: "cron", config: next },
        { onSuccess: () => onClose() },
      );
    }
  }

  return (
    <form className="grid gap-4" onSubmit={submit} noValidate>
      {general && <ErrorNote>{general}</ErrorNote>}
      <div className="grid grid-cols-[1fr_1fr] gap-3">
        <Field
          label="Cron expression"
          htmlFor={`${id}-cron`}
          message={byPath["config/expression"]}
          hint="Minute, hour, day of month, month, day of week."
        >
          <Input
            id={`${id}-cron`}
            className="font-mono"
            value={expression}
            spellCheck={false}
            aria-invalid={byPath["config/expression"] ? true : undefined}
            onChange={(event) => setExpression(event.target.value)}
          />
        </Field>
        <Field
          label="Timezone"
          htmlFor={`${id}-zone`}
          message={byPath["config/timezone"]}
        >
          <Input
            id={`${id}-zone`}
            list={`${id}-zones`}
            value={timezone}
            spellCheck={false}
            aria-invalid={byPath["config/timezone"] ? true : undefined}
            onChange={(event) => setTimezone(event.target.value)}
          />
          <datalist id={`${id}-zones`}>
            {zones.map((zone) => (
              <option key={zone} value={zone} />
            ))}
          </datalist>
        </Field>
      </div>

      <section
        aria-label="Schedule preview"
        className="grid gap-2 rounded-lg border border-border bg-muted/30 p-3"
      >
        {"error" in preview ? (
          <p role="status" className="text-sm text-muted-foreground">
            {preview.error}
          </p>
        ) : (
          <>
            <p className="text-sm font-medium">{preview.words}</p>
            <div>
              <p className="mb-1 text-xs text-muted-foreground">
                Next fire times
              </p>
              <ol className="grid gap-0.5 font-mono text-xs">
                {preview.fires.map((fire) => (
                  <li key={fire.toISOString()}>
                    {fire.toLocaleString(undefined, {
                      timeZone: timezone,
                      weekday: "short",
                      year: "numeric",
                      month: "short",
                      day: "numeric",
                      hour: "2-digit",
                      minute: "2-digit",
                      timeZoneName: "short",
                    })}
                  </li>
                ))}
              </ol>
            </div>
          </>
        )}
      </section>

      <DialogFooter>
        {trigger && (
          <DeleteControl
            workflowId={workflowId}
            trigger={trigger}
            onDeleted={onClose}
          />
        )}
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={mutation.isPending}>
          {trigger ? "Save" : "Create schedule"}
        </Button>
      </DialogFooter>
    </form>
  );
}

// ---- polling ---------------------------------------------------------------------------------

function linesOf(map: unknown, separator: string): string {
  if (typeof map !== "object" || map === null) return "";
  return Object.entries(map as Record<string, unknown>)
    .map(([name, value]) => `${name}${separator}${String(value)}`)
    .join("\n");
}

/** `Name: value` lines (or `name=value` for a query) as a map. Blank lines are skipped. */
function mapOf(text: string, separator: string): Record<string, string> {
  const result: Record<string, string> = {};
  for (const line of text.split("\n")) {
    const at = line.indexOf(separator);
    if (at <= 0) continue;
    result[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }
  return result;
}

const REQUEST_CREDENTIAL_KINDS = ["bearer", "header", "basic", "query"];

type SearchKind = "ALL" | "UNSEEN" | "FROM" | "SUBJECT";
const SEARCH_KINDS: SearchKind[] = ["ALL", "UNSEEN", "FROM", "SUBJECT"];

/** The search keyword of a stored IMAP search text (`FROM a@b`, `UNSEEN`, ...). */
function searchKindOf(text: unknown): SearchKind {
  const head = typeof text === "string" ? text.split(" ")[0].toUpperCase() : "";
  return SEARCH_KINDS.find((kind) => kind === head) ?? "ALL";
}

/** The value after the keyword of a stored IMAP search text, or "". */
function searchValueOf(text: unknown): string {
  if (typeof text !== "string") return "";
  const at = text.indexOf(" ");
  return at < 0 ? "" : text.slice(at + 1);
}

/** The IMAP search text the server stores: the keyword, then the value for FROM and SUBJECT. */
function searchTextOf(kind: SearchKind, value: string): string {
  return kind === "FROM" || kind === "SUBJECT"
    ? `${kind} ${value.trim()}`
    : kind;
}

function PollEditor({ workflowId, trigger, onClose }: EditorProps) {
  const id = useId();
  const create = useCreateTrigger(workflowId);
  const update = useUpdateTrigger(workflowId);
  const config = trigger?.config ?? {};
  const request = (config.request ?? {}) as Record<string, unknown>;
  const [method, setMethod] = useState(
    typeof request.method === "string" ? request.method : "GET",
  );
  const [url, setUrl] = useState(
    typeof request.url === "string" ? request.url : "",
  );
  const [headers, setHeaders] = useState(linesOf(request.headers, ": "));
  const [query, setQuery] = useState(linesOf(request.query, "="));
  const [credentialId, setCredentialId] = useState<string | undefined>(
    typeof request.credential_id === "string"
      ? request.credential_id
      : undefined,
  );
  const [items, setItems] = useState(
    typeof config.items === "string" ? config.items : "$",
  );
  const [dedupeKey, setDedupeKey] = useState(
    typeof config.dedupe_key === "string" ? config.dedupe_key : "id",
  );
  const [interval, setInterval] = useState(
    typeof config.interval_s === "number" ? config.interval_s : 300,
  );
  const [source, setSource] = useState<"http" | "imap">(
    config.source === "imap" ? "imap" : "http",
  );
  const [imapCredentialId, setImapCredentialId] = useState<string | undefined>(
    typeof config.credential_id === "string" ? config.credential_id : undefined,
  );
  const [mailbox, setMailbox] = useState(
    typeof config.mailbox === "string" ? config.mailbox : "INBOX",
  );
  const [searchKind, setSearchKind] = useState<SearchKind>(
    searchKindOf(config.search),
  );
  const [searchValue, setSearchValue] = useState(searchValueOf(config.search));
  const mutation = trigger ? update : create;
  const { general, byPath } = problemsOf(mutation.error);

  function submit(event: FormEvent) {
    event.preventDefault();
    if (source === "imap") {
      const imapConfig = {
        source: "imap",
        credential_id: imapCredentialId,
        mailbox: mailbox.trim() || "INBOX",
        search: searchTextOf(searchKind, searchValue),
        interval_s: interval,
      };
      submitConfig(imapConfig);
      return;
    }
    const nextRequest: Record<string, unknown> = {
      ...request,
      method,
      url: url.trim(),
      headers: mapOf(headers, ":"),
      query: mapOf(query, "="),
    };
    if (credentialId === undefined) delete nextRequest.credential_id;
    else nextRequest.credential_id = credentialId;
    // Not spread from the stored config: a Trigger that was an IMAP source carries its keys.
    submitConfig({
      request: nextRequest,
      items: items.trim(),
      dedupe_key: dedupeKey.trim(),
      interval_s: interval,
    });
  }

  function submitConfig(next: Record<string, unknown>) {
    if (trigger) {
      update.mutate(
        { id: trigger.id, config: next },
        { onSuccess: () => onClose() },
      );
    } else {
      create.mutate(
        { kind: "poll", config: next },
        { onSuccess: () => onClose() },
      );
    }
  }

  return (
    <form
      className="grid max-h-[70vh] gap-4 overflow-y-auto pr-1"
      onSubmit={submit}
      noValidate
    >
      {general && <ErrorNote>{general}</ErrorNote>}
      {trigger?.disabled_reason && (
        <ErrorNote>
          This trigger switched itself off: {trigger.disabled_reason}. Saving it
          turns it back on.
        </ErrorNote>
      )}
      <Field label="Source" htmlFor={`${id}-source`}>
        <NativeSelect
          id={`${id}-source`}
          value={source}
          onChange={(event) =>
            setSource(event.target.value === "imap" ? "imap" : "http")
          }
        >
          <option value="http">HTTP request</option>
          <option value="imap">IMAP mailbox (email)</option>
        </NativeSelect>
      </Field>
      {source === "imap" ? (
        <>
          <p className="text-sm text-muted-foreground">
            For Gmail use imap.gmail.com, port 993, SSL, and an app password
            (needs 2-Step Verification).
          </p>
          <Field
            label="Credential"
            htmlFor={`${id}-imap-credential`}
            message={byPath["config/credential_id"]}
            hint="An IMAP credential: the server, the login and the password."
          >
            <CredentialSelect
              id={`${id}-imap-credential`}
              value={imapCredentialId}
              kinds={["imap"]}
              onChange={setImapCredentialId}
            />
          </Field>
          <div className="grid grid-cols-[1fr_1fr_8rem] gap-3">
            <Field
              label="Mailbox"
              htmlFor={`${id}-mailbox`}
              message={byPath["config/mailbox"]}
            >
              <Input
                id={`${id}-mailbox`}
                value={mailbox}
                spellCheck={false}
                onChange={(event) => setMailbox(event.target.value)}
              />
            </Field>
            <Field
              label="Messages"
              htmlFor={`${id}-search`}
              message={byPath["config/search"]}
            >
              <NativeSelect
                id={`${id}-search`}
                value={searchKind}
                onChange={(event) =>
                  setSearchKind(searchKindOf(event.target.value))
                }
              >
                <option value="ALL">All messages</option>
                <option value="UNSEEN">Unread messages</option>
                <option value="FROM">From an address</option>
                <option value="SUBJECT">Subject contains</option>
              </NativeSelect>
            </Field>
            <Field
              label="Every (seconds)"
              htmlFor={`${id}-interval`}
              message={byPath["config/interval_s"]}
            >
              <Input
                id={`${id}-interval`}
                type="number"
                min={1}
                value={Number.isNaN(interval) ? "" : interval}
                onChange={(event) => setInterval(event.target.valueAsNumber)}
              />
            </Field>
          </div>
          {(searchKind === "FROM" || searchKind === "SUBJECT") && (
            <Field
              label={searchKind === "FROM" ? "Sender address" : "Subject text"}
              htmlFor={`${id}-search-value`}
              message={byPath["config/search"]}
            >
              <Input
                id={`${id}-search-value`}
                value={searchValue}
                spellCheck={false}
                onChange={(event) => setSearchValue(event.target.value)}
              />
            </Field>
          )}
        </>
      ) : (
        <>
          <div className="grid grid-cols-[7rem_1fr] gap-3">
            <Field
              label="Method"
              htmlFor={`${id}-method`}
              message={byPath["config/request/method"]}
            >
              <NativeSelect
                id={`${id}-method`}
                value={method}
                onChange={(event) => setMethod(event.target.value)}
              >
                <option>GET</option>
                <option>POST</option>
              </NativeSelect>
            </Field>
            <Field
              label="URL"
              htmlFor={`${id}-url`}
              message={byPath["config/request/url"]}
            >
              <Input
                id={`${id}-url`}
                value={url}
                placeholder="https://example.com/api/items"
                aria-invalid={byPath["config/request/url"] ? true : undefined}
                onChange={(event) => setUrl(event.target.value)}
              />
            </Field>
          </div>
          <div className="grid grid-cols-2 gap-3">
            <Field
              label="Headers (optional)"
              htmlFor={`${id}-headers`}
              message={byPath["config/request/headers"]}
              hint="One per line: Name: value"
            >
              <Textarea
                id={`${id}-headers`}
                rows={3}
                value={headers}
                spellCheck={false}
                onChange={(event) => setHeaders(event.target.value)}
              />
            </Field>
            <Field
              label="Query (optional)"
              htmlFor={`${id}-query`}
              message={byPath["config/request/query"]}
              hint="One per line: name=value"
            >
              <Textarea
                id={`${id}-query`}
                rows={3}
                value={query}
                spellCheck={false}
                onChange={(event) => setQuery(event.target.value)}
              />
            </Field>
          </div>
          <Field
            label="Credential (optional)"
            htmlFor={`${id}-credential`}
            message={byPath["config/request/credential_id"]}
          >
            <CredentialSelect
              id={`${id}-credential`}
              value={credentialId}
              kinds={REQUEST_CREDENTIAL_KINDS}
              onChange={setCredentialId}
            />
          </Field>
          <div className="grid grid-cols-[1fr_1fr_8rem] gap-3">
            <Field
              label="Items in the response"
              htmlFor={`${id}-items`}
              message={byPath["config/items"]}
              hint="An expression that returns the list of items."
            >
              <Input
                id={`${id}-items`}
                className="font-mono"
                value={items}
                spellCheck={false}
                aria-invalid={byPath["config/items"] ? true : undefined}
                onChange={(event) => setItems(event.target.value)}
              />
            </Field>
            <Field
              label="Item identity field"
              htmlFor={`${id}-identity`}
              message={byPath["config/dedupe_key"]}
              hint="Tells a new item from one already seen, for example id."
            >
              <Input
                id={`${id}-identity`}
                className="font-mono"
                value={dedupeKey}
                spellCheck={false}
                aria-invalid={byPath["config/dedupe_key"] ? true : undefined}
                onChange={(event) => setDedupeKey(event.target.value)}
              />
            </Field>
            <Field
              label="Every (seconds)"
              htmlFor={`${id}-interval`}
              message={byPath["config/interval_s"]}
            >
              <Input
                id={`${id}-interval`}
                type="number"
                min={1}
                value={Number.isNaN(interval) ? "" : interval}
                onChange={(event) => setInterval(event.target.valueAsNumber)}
              />
            </Field>
          </div>
        </>
      )}
      <DialogFooter>
        {trigger && (
          <DeleteControl
            workflowId={workflowId}
            trigger={trigger}
            onDeleted={onClose}
          />
        )}
        <Button variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        <Button type="submit" disabled={mutation.isPending}>
          {trigger ? "Save" : "Create polling trigger"}
        </Button>
      </DialogFooter>
    </form>
  );
}
