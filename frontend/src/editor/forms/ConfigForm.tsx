/**
 * The config form of one Node, generated from its config JSON Schema with react-jsonschema-form
 * (ticket 44, spec "Frontend"). Nothing here depends on a Node type: the schema and its widget
 * markers say everything the form needs.
 */
import Form from "@rjsf/core";
import validator from "@rjsf/validator-ajv8";
import { useMemo } from "react";
import type { TemplateSamples } from "./autocomplete";
import { type JsonSchema, prepareSchema, uiSchemaFor } from "./schema";
import {
  BaseInputTemplate,
  CheckboxWidget,
  FieldTemplate,
  ObjectFieldTemplate,
  SelectWidget,
} from "./templates";
import {
  CredentialWidget,
  ExpressionWidget,
  type FormContext,
  JsonField,
  TemplateWidget,
} from "./widgets";

const WIDGETS = {
  awTemplate: TemplateWidget,
  awExpression: ExpressionWidget,
  awCredential: CredentialWidget,
  SelectWidget,
  CheckboxWidget,
};

const FIELDS = { awJson: JsonField };

const TEMPLATES = { BaseInputTemplate, FieldTemplate, ObjectFieldTemplate };

export interface ConfigFormProps {
  /** The Node type's config JSON Schema, as the backend serves it. */
  schema: JsonSchema;
  config: Record<string, unknown>;
  /** The keys of the Nodes upstream of this one, for Template autocomplete. */
  ancestors: string[];
  /** The last Run's data: completion follows its shape and the preview uses it. */
  samples?: TemplateSamples;
  /** The server's problems with this config, by top-level field name. Their fields are underlined. */
  issues?: Readonly<Record<string, string>>;
  /** Called with the whole config after each user edit. Showing the form does not call it. */
  onChange: (config: Record<string, unknown>) => void;
}

export function ConfigForm({
  schema,
  config,
  ancestors,
  samples,
  issues,
  onChange,
}: ConfigFormProps) {
  const prepared = useMemo(() => prepareSchema(schema), [schema]);
  const uiSchema = useMemo(() => uiSchemaFor(schema), [schema]);
  const ancestorsKey = ancestors.join("\n");
  const formContext = useMemo<FormContext>(
    () => ({
      ancestors: ancestorsKey === "" ? [] : ancestorsKey.split("\n"),
      samples,
      issues,
    }),
    [ancestorsKey, samples, issues],
  );

  if (Object.keys(prepared.properties ?? {}).length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        This Node type has no settings.
      </p>
    );
  }

  return (
    <Form
      schema={prepared}
      uiSchema={uiSchema}
      formData={config}
      validator={validator}
      widgets={WIDGETS}
      fields={FIELDS}
      templates={TEMPLATES}
      formContext={formContext}
      noHtml5Validate
      onChange={({ formData }, id) => {
        // rjsf fills in schema defaults on mount with no field id; only a user's edit names one.
        if (id === undefined) return;
        onChange((formData ?? {}) as Record<string, unknown>);
      }}
    >
      {true}
    </Form>
  );
}
