import { describe, expect, it } from "vitest";
import realSchemas from "./fixtures/real-node-schemas.json";
import {
  type JsonSchema,
  prepareSchema,
  uiSchemaFor,
  widgetFor,
} from "./schema";

const real = realSchemas as Record<string, JsonSchema>;

/** A Node type the frontend has never heard of: only its schema exists. */
const invented: JsonSchema = {
  type: "object",
  required: ["sheet"],
  properties: {
    sheet: { type: "string", title: "Sheet", "x-aw-widget": "template" },
    formula: { type: "string", title: "Formula", "x-aw-widget": "expression" },
    account: {
      anyOf: [{ type: "string", format: "uuid" }, { type: "null" }],
      default: null,
      title: "Account",
      "x-aw-widget": "credential",
      "x-aw-credential-kinds": ["bearer"],
    },
    rows: { type: "integer", title: "Rows" },
  },
};

describe("widgetFor", () => {
  it("reads the widget marker the backend puts on a field", () => {
    expect(widgetFor({ "x-aw-widget": "template" })).toBe("template");
  });

  it("is undefined for a field with no marker, or an unknown one", () => {
    expect(widgetFor({ type: "string" })).toBeUndefined();
    expect(widgetFor({ "x-aw-widget": "something-new" })).toBeUndefined();
  });
});

describe("uiSchemaFor", () => {
  it("maps each marked field to a custom widget, whatever the Node type is", () => {
    const ui = uiSchemaFor(invented);
    expect(ui).toEqual({
      sheet: { "ui:widget": "awTemplate" },
      formula: { "ui:widget": "awExpression" },
      account: { "ui:widget": "awCredential" },
    });
  });

  it("marks the real HTTP and Email fields the backend declares", () => {
    expect(uiSchemaFor(real.http as JsonSchema)).toMatchObject({
      url: { "ui:widget": "awTemplate" },
      select: { "ui:widget": "awExpression" },
      credential_id: { "ui:widget": "awCredential" },
    });
    expect(uiSchemaFor(real.transform as JsonSchema)).toEqual({
      expression: { "ui:widget": "awExpression" },
    });
  });

  it("leaves plain fields to the default widgets", () => {
    expect(uiSchemaFor(invented)).not.toHaveProperty("rows");
  });
});

describe("prepareSchema", () => {
  it("collapses an optional field to its one real type, keeping the editor markers", () => {
    const prepared = prepareSchema(invented);
    const account = prepared.properties?.account as JsonSchema;
    expect(account.anyOf).toBeUndefined();
    expect(account.type).toBe("string");
    expect(account["x-aw-credential-kinds"]).toEqual(["bearer"]);
    expect(account["x-aw-widget"]).toBe("credential");
  });

  it("drops a null default, so a blank optional field is not filled in on mount", () => {
    const account = prepareSchema(invented).properties?.account as JsonSchema;
    expect(account).not.toHaveProperty("default");
  });

  it("does not change the schema it was given", () => {
    const before = JSON.stringify(invented);
    prepareSchema(invented);
    expect(JSON.stringify(invented)).toBe(before);
  });

  it("leaves a plain required field as it is", () => {
    const prepared = prepareSchema(invented);
    expect(prepared.properties?.rows).toEqual({
      type: "integer",
      title: "Rows",
    });
    expect(prepared.required).toEqual(["sheet"]);
  });
});
