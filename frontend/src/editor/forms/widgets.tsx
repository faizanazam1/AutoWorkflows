/**
 * The three custom widgets the generated forms use (spec "Frontend": a Template field with
 * autocomplete and a live preview, a credential picker, and an Expression field). Each is picked
 * by the field's `x-aw-widget` marker through the uiSchema, never by a Node type's name.
 */
import type { WidgetProps } from "@rjsf/utils";
import { useEffect, useState } from "react";
import { useCredentialsQuery } from "../../api/queries/credentials";
import {
  ampersandWarning,
  placeholdersOf,
  renderTemplate,
  syntaxProblem,
  type TemplatePreview,
} from "../../expressions/template";
import { sampleInput } from "./autocomplete";
import { CompletingInput } from "./CompletingInput";

/** What ConfigForm passes to every widget through rjsf's formContext. */
export interface FormContext {
  /** The keys of the Nodes upstream of the one being edited. */
  ancestors: string[];
}

function ancestorsOf(props: WidgetProps): string[] {
  const context = props.registry.formContext as FormContext | undefined;
  return context?.ancestors ?? [];
}

function textOf(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function Warnings({ messages }: { messages: string[] }) {
  if (messages.length === 0) return null;
  return (
    <ul className="aw-warnings" role="status">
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
): TemplatePreview | null {
  const key = ancestors.join("\n");
  const [result, setResult] = useState<{
    text: string;
    preview: TemplatePreview;
  } | null>(null);

  useEffect(() => {
    if (!text.includes("{{")) return;
    let live = true;
    const sample = sampleInput(key === "" ? [] : key.split("\n"));
    void renderTemplate(text, sample).then((preview) => {
      if (live) setResult({ text, preview });
    });
    return () => {
      live = false;
    };
  }, [text, key]);

  return result !== null && result.text === text ? result.preview : null;
}

function PreviewLines({ preview }: { preview: TemplatePreview }) {
  return (
    <section aria-label="Preview" className="aw-preview">
      <ul>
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
  const preview = useTemplatePreview(text, ancestors);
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
        required={props.required}
        disabled={props.disabled || props.readonly}
        onBlur={() => props.onBlur(props.id, props.value)}
        onFocus={() => props.onFocus(props.id, props.value)}
      />
      {preview !== null && <PreviewLines preview={preview} />}
      <Warnings messages={warnings} />
    </>
  );
}

export function ExpressionWidget(props: WidgetProps) {
  const text = textOf(props.value);
  const ancestors = ancestorsOf(props);
  const problem = text === "" ? null : syntaxProblem(text);
  const warning = ampersandWarning(text);

  return (
    <>
      <CompletingInput
        id={props.id}
        value={text}
        onChange={props.onChange}
        ancestors={ancestors}
        multiline
        required={props.required}
        disabled={props.disabled || props.readonly}
        onBlur={() => props.onBlur(props.id, props.value)}
        onFocus={() => props.onFocus(props.id, props.value)}
      />
      {problem !== null && (
        <p role="alert" className="aw-problem">
          {problem}
        </p>
      )}
      <Warnings messages={warning === null ? [] : [warning]} />
    </>
  );
}

/** Picks one of the Workspace's credentials, offering only the kinds the field allows. */
export function CredentialWidget(props: WidgetProps) {
  const query = useCredentialsQuery();
  const kinds = Array.isArray(props.schema["x-aw-credential-kinds"])
    ? (props.schema["x-aw-credential-kinds"] as string[])
    : [];
  const options = (query.data?.items ?? []).filter(
    (credential) => kinds.length === 0 || kinds.includes(credential.kind),
  );
  const value = typeof props.value === "string" ? props.value : "";

  return (
    <div className="aw-field">
      <select
        id={props.id}
        value={value}
        disabled={props.disabled || props.readonly || query.isPending}
        onChange={(event) =>
          props.onChange(
            event.target.value === "" ? undefined : event.target.value,
          )
        }
        onBlur={() => props.onBlur(props.id, props.value)}
        onFocus={() => props.onFocus(props.id, props.value)}
      >
        <option value="">No credential</option>
        {options.map((credential) => (
          <option key={credential.id} value={credential.id}>
            {credential.name} ({credential.kind})
          </option>
        ))}
      </select>
      {query.isError && <p role="alert">Could not load credentials.</p>}
      {query.isSuccess && options.length === 0 && (
        <p className="aw-hint">
          No credential of kind {kinds.join(" or ")} yet. Add one under
          Credentials.
        </p>
      )}
    </div>
  );
}
