/**
 * Turns a Node type's config JSON Schema into what the form needs (ticket 44).
 *
 * The widget for a field comes only from the markers the backend puts on it (`x-aw-widget`,
 * `x-aw-credential-kinds`, see nodes/sdk.py). Nothing here reads a Node type's name, so a new
 * type gets its custom widgets with no frontend change.
 */

export type JsonSchema = {
  type?: string;
  properties?: Record<string, JsonSchema>;
  anyOf?: JsonSchema[];
  default?: unknown;
  [keyword: string]: unknown;
};

/** The custom widgets the editor knows, by the marker value the backend uses. */
export type FieldWidget = "template" | "expression" | "credential";

/** The rjsf widget name each marker maps to (registered in ConfigForm). */
export const WIDGET_NAMES: Record<FieldWidget, string> = {
  template: "awTemplate",
  expression: "awExpression",
  credential: "awCredential",
};

const KNOWN: readonly string[] = Object.keys(WIDGET_NAMES);

export function widgetFor(field: JsonSchema): FieldWidget | undefined {
  const marker = field["x-aw-widget"];
  return typeof marker === "string" && KNOWN.includes(marker)
    ? (marker as FieldWidget)
    : undefined;
}

function isNullSchema(option: JsonSchema): boolean {
  return option.type === "null";
}

/**
 * A copy of the schema the form can render: an optional field (`anyOf: [T, null]`, which is how
 * Pydantic writes `T | None`) becomes T, and a null default is dropped so the blank field is not
 * filled in on mount. Other keywords are kept, markers included.
 */
export function prepareSchema(schema: JsonSchema): JsonSchema {
  let current: JsonSchema = schema;
  const options = schema.anyOf;
  if (Array.isArray(options) && options.length === 2) {
    const real = options.filter((option) => !isNullSchema(option));
    const [only] = real;
    if (real.length === 1 && only !== undefined) {
      const { anyOf: _anyOf, default: fallback, ...outer } = schema;
      current = { ...only, ...outer };
      if (fallback !== null) current.default = fallback;
    }
  }
  if (current.default === null) {
    const { default: _default, ...rest } = current;
    current = rest;
  }
  if (current.properties) {
    const properties: Record<string, JsonSchema> = {};
    for (const [name, field] of Object.entries(current.properties)) {
      properties[name] = prepareSchema(field);
    }
    current = { ...current, properties };
  }
  return current;
}

/** True for a property whose schema says nothing about its type (a free-form JSON value). */
function isFreeForm(field: JsonSchema): boolean {
  return !(
    "type" in field ||
    "anyOf" in field ||
    "oneOf" in field ||
    "allOf" in field ||
    "$ref" in field ||
    "enum" in field ||
    "const" in field
  );
}

/** The rjsf uiSchema that selects the custom widgets, for every marked field (nested objects too). */
export function uiSchemaFor(schema: JsonSchema): Record<string, unknown> {
  const ui: Record<string, unknown> = {};
  for (const [name, field] of Object.entries(schema.properties ?? {})) {
    const entry: Record<string, unknown> = uiSchemaFor(field);
    const widget = widgetFor(field);
    if (widget !== undefined) entry["ui:widget"] = WIDGET_NAMES[widget];
    else if (isFreeForm(field)) entry["ui:field"] = "awJson";
    if (Object.keys(entry).length > 0) ui[name] = entry;
  }
  return ui;
}
