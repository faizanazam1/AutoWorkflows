/**
 * The three custom widgets the generated forms use (spec "Frontend": a Template field with
 * autocomplete and a live preview, a credential picker, and an Expression field). Each is picked
 * by the field's `x-aw-widget` marker through the uiSchema, never by a Node type's name.
 */
import type { FieldProps, WidgetProps } from "@rjsf/utils";
import { useEffect, useState } from "react";
import { CredentialSelect } from "../../credentials/CredentialSelect";
import {
  ampersandWarning,
  placeholdersOf,
  renderTemplate,
  syntaxProblem,
  type TemplatePreview,
} from "../../expressions/template";
import { sampleInput, type TemplateSamples } from "./autocomplete";
import { CompletingInput } from "./CompletingInput";

/** What ConfigForm passes to every widget through rjsf's formContext. */
export interface FormContext {
  /** The keys of the Nodes upstream of the one being edited. */
  ancestors: string[];
  /** The last Run's data, for completion and the preview. */
  samples?: TemplateSamples;
  /** Problems the server reported for this Node's config, by top-level field name. */
  issues?: Readonly<Record<string, string>>;
}

function contextOf(props: WidgetProps): FormContext | undefined {
  return props.registry.formContext as FormContext | undefined;
}

function ancestorsOf(props: WidgetProps): string[] {
  return contextOf(props)?.ancestors ?? [];
}

/** The server's message for this field, if the Draft's last validation named it. */
function serverProblem(props: WidgetProps): string | undefined {
  return contextOf(props)?.issues?.[props.name];
}

function textOf(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function Warnings({ messages }: { messages: string[] }) {
  if (messages.length === 0) return null;
  return (
    <ul className="grid gap-0.5 text-xs text-warning" role="status">
      {messages.map((message) => (
        <li key={message}>{message}</li>
      ))}
    </ul>
  );
}

/** Evaluates the Template against the empty sample. Stale answers for older text are dropped. */
function useTemplatePreview(
  text: string,
  ancestors: string[],
  samples: TemplateSamples | undefined,
): TemplatePreview | null {
  const key = ancestors.join("\n");
  const [result, setResult] = useState<{
    text: string;
    preview: TemplatePreview;
  } | null>(null);

  useEffect(() => {
    if (!text.includes("{{")) return;
    let live = true;
    const sample = sampleInput(key === "" ? [] : key.split("\n"), samples);
    void renderTemplate(text, sample).then((preview) => {
      if (live) setResult({ text, preview });
    });
    return () => {
      live = false;
    };
  }, [text, key, samples]);

  return result !== null && result.text === text ? result.preview : null;
}

function PreviewLines({ preview }: { preview: TemplatePreview }) {
  return (
    <section
      aria-label="Preview"
      className="grid gap-1 rounded-md border border-border bg-muted/30 px-2.5 py-2 text-xs text-muted-foreground"
    >
      <ul className="grid gap-0.5">
        {preview.placeholders.map((placeholder) => (
          <li key={placeholder.start}>
            <code>{`{{ ${placeholder.source} }}`}</code> → {placeholder.display}
            {placeholder.problem === "template_undefined"
              ? " (fatal at run: template_undefined)"
              : ""}
          </li>
        ))}
      </ul>
      <p>
        Result:{" "}
        {preview.text === null ? (
          <span>cannot render yet, see the placeholders above</span>
        ) : (
          <code>{preview.text === "" ? "(empty)" : preview.text}</code>
        )}
      </p>
    </section>
  );
}

export function TemplateWidget(props: WidgetProps) {
  const text = textOf(props.value);
  const ancestors = ancestorsOf(props);
  const samples = contextOf(props)?.samples;
  const preview = useTemplatePreview(text, ancestors, samples);
  const problem = serverProblem(props);
  const warnings = placeholdersOf(text)
    .map((placeholder) => ampersandWarning(placeholder.source))
    .filter((message): message is string => message !== null);

  return (
    <>
      <CompletingInput
        id={props.id}
        value={text}
        onChange={props.onChange}
        ancestors={ancestors}
        samples={samples}
        invalid={problem !== undefined}
        required={props.required}
        disabled={props.disabled || props.readonly}
        onBlur={() => props.onBlur(props.id, props.value)}
        onFocus={() => props.onFocus(props.id, props.value)}
      />
      {problem !== undefined && (
        <p role="alert" className="text-xs text-danger">
          {problem}
        </p>
      )}
      {preview !== null && <PreviewLines preview={preview} />}
      <Warnings messages={warnings} />
    </>
  );
}

export function ExpressionWidget(props: WidgetProps) {
  const text = textOf(props.value);
  const ancestors = ancestorsOf(props);
  const local = text === "" ? null : syntaxProblem(text);
  const problem = serverProblem(props) ?? local;
  const warning = ampersandWarning(text);

  return (
    <>
      <CompletingInput
        id={props.id}
        value={text}
        onChange={props.onChange}
        ancestors={ancestors}
        samples={contextOf(props)?.samples}
        invalid={problem !== null}
        multiline
        required={props.required}
        disabled={props.disabled || props.readonly}
        onBlur={() => props.onBlur(props.id, props.value)}
        onFocus={() => props.onFocus(props.id, props.value)}
      />
      {problem !== null && (
        <p role="alert" className="text-xs text-danger">
          {problem}
        </p>
      )}
      <Warnings messages={warning === null ? [] : [warning]} />
    </>
  );
}

/** Picks one of the Workspace's credentials, offering only the kinds the field allows. */
export function CredentialWidget(props: WidgetProps) {
  const kinds = Array.isArray(props.schema["x-aw-credential-kinds"])
    ? (props.schema["x-aw-credential-kinds"] as string[])
    : [];
  return (
    <CredentialSelect
      id={props.id}
      value={typeof props.value === "string" ? props.value : undefined}
      kinds={kinds}
      disabled={props.disabled || props.readonly}
      onChange={props.onChange}
      onBlur={() => props.onBlur(props.id, props.value)}
      onFocus={() => props.onFocus(props.id, props.value)}
    />
  );
}

/** A free-form value (a schema with no type, such as a request body) edited as JSON text. */
export function JsonField(props: FieldProps) {
  const { idSchema, formData, onChange, schema, name, disabled, readonly } =
    props;
  const stored =
    formData === undefined ? "" : JSON.stringify(formData, null, 2);
  const [text, setText] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const shown = text ?? stored;

  function edit(next: string) {
    setText(next);
    if (next.trim() === "") {
      setProblem(null);
      onChange(undefined);
      return;
    }
    try {
      onChange(JSON.parse(next));
      setProblem(null);
    } catch {
      setProblem("Not valid JSON yet. The last valid value is kept.");
    }
  }

  return (
    <div className="grid content-start gap-1.5">
      <label
        htmlFor={idSchema.$id}
        className="text-xs font-medium text-muted-foreground"
      >
        {typeof schema.title === "string" ? schema.title : name}
      </label>
      <textarea
        id={idSchema.$id}
        rows={4}
        spellCheck={false}
        disabled={disabled || readonly}
        value={shown}
        aria-invalid={problem !== null ? true : undefined}
        placeholder="JSON, for example {}"
        className="min-h-20 w-full rounded-md border border-input bg-background px-3 py-2 font-mono text-[13px] shadow-sm focus-visible:border-ring focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/40 aria-invalid:border-danger"
        onChange={(event) => edit(event.target.value)}
        onBlur={() => setText(null)}
      />
      {problem !== null && (
        <p role="alert" className="text-xs text-danger">
          {problem}
        </p>
      )}
    </div>
  );
}
