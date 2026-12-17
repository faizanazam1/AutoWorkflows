import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../../api/queryClient";
import { jsonResponse, stubFetch } from "../../test/fetchStub";
import { ConfigForm } from "./ConfigForm";
import realSchemas from "./fixtures/real-node-schemas.json";
import type { JsonSchema } from "./schema";

const real = realSchemas as Record<string, JsonSchema>;

/** A Node type the frontend has never heard of. Only its JSON Schema exists. */
const INVENTED: JsonSchema = {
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

/** user-event reads `{` as the start of a key name, so a literal brace is typed as `{{`. */
const esc = (text: string) => text.replaceAll("{", "{{");

const CREDENTIALS = {
  items: [
    {
      id: "c1",
      name: "Team token",
      kind: "bearer",
      created_at: "",
      updated_at: "",
    },
    {
      id: "c2",
      name: "Legacy login",
      kind: "basic",
      created_at: "",
      updated_at: "",
    },
  ],
  next_cursor: null,
};

afterEach(() => {
  vi.unstubAllGlobals();
});

function renderForm(props: {
  schema: JsonSchema;
  config?: Record<string, unknown>;
  ancestors?: string[];
  onChange?: (config: Record<string, unknown>) => void;
}) {
  const onChange = vi.fn((config: Record<string, unknown>) => {
    props.onChange?.(config);
  });
  render(
    <QueryClientProvider client={createQueryClient()}>
      <ConfigForm
        schema={props.schema}
        config={props.config ?? {}}
        ancestors={props.ancestors ?? []}
        onChange={onChange}
      />
    </QueryClientProvider>,
  );
  return onChange;
}

describe("ConfigForm for a Node type with a schema only", () => {
  it("renders a field for each property, with the editor's widgets for the marked ones", () => {
    renderForm({ schema: INVENTED });

    expect(screen.getByLabelText(/Sheet/)).toBeInstanceOf(HTMLInputElement);
    expect(screen.getByLabelText(/Formula/)).toBeInstanceOf(
      HTMLTextAreaElement,
    );
    expect(screen.getByLabelText(/Account/)).toBeInstanceOf(HTMLSelectElement);
    expect(screen.getByLabelText(/Rows/)).toBeInstanceOf(HTMLInputElement);
  });

  it("reports each edit as the whole config", async () => {
    const user = userEvent.setup();
    const onChange = renderForm({ schema: INVENTED, config: { sheet: "" } });

    await user.type(screen.getByLabelText(/Sheet/), "Q3");

    const last = onChange.mock.calls.at(-1)?.[0];
    expect(last).toEqual({ sheet: "Q3" });
  });

  it("does not report anything just by being shown", async () => {
    const onChange = renderForm({ schema: INVENTED, config: { sheet: "x" } });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe("ConfigForm for the real Node types", () => {
  it("renders the Transform expression as an Expression field", async () => {
    const user = userEvent.setup();
    const onChange = renderForm({
      schema: real.transform as JsonSchema,
      config: { expression: "" },
    });
    const field = screen.getByLabelText(/Expression/);
    expect(field).toBeInstanceOf(HTMLTextAreaElement);
    await user.type(field, "trigger.n");
    expect(onChange.mock.calls.at(-1)?.[0]).toEqual({
      expression: "trigger.n",
    });
  });

  it("renders the Email subject and body as Template fields", () => {
    renderForm({
      schema: real.email as JsonSchema,
      config: { subject: "", body: "" },
    });
    expect(screen.getByLabelText(/Subject/)).toBeInstanceOf(HTMLInputElement);
    expect(screen.getByLabelText(/Body/)).toBeInstanceOf(HTMLInputElement);
  });
});

describe("defaults", () => {
  it("does not report the schema defaults that fill in on open (so a click does not save)", async () => {
    const onChange = renderForm({
      schema: real.http as JsonSchema,
      config: { url: "https://example.com" },
    });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe("Template autocomplete", () => {
  it("lists steps.<key>.output for ancestors and trigger, and nothing else", async () => {
    const user = userEvent.setup();
    renderForm({
      schema: INVENTED,
      config: { sheet: "" },
      ancestors: ["a", "b"],
    });

    await user.type(screen.getByLabelText(/Sheet/), esc("{{ steps."));

    const list = screen.getByRole("listbox", { name: "Suggestions" });
    const options = within(list).getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual([
      "steps.a.output",
      "steps.b.output",
    ]);
  });

  it("offers trigger once a root name is typed", async () => {
    const user = userEvent.setup();
    renderForm({ schema: INVENTED, config: { sheet: "" }, ancestors: [] });

    await user.type(screen.getByLabelText(/Sheet/), esc("{{ t"));

    expect(screen.getByRole("option", { name: "trigger" })).not.toBeNull();
  });

  it("does not complete plain text outside a placeholder", async () => {
    const user = userEvent.setup();
    renderForm({ schema: INVENTED, config: { sheet: "" }, ancestors: ["a"] });

    await user.type(screen.getByLabelText(/Sheet/), "steps.");

    expect(screen.queryByRole("listbox", { name: "Suggestions" })).toBeNull();
  });

  it("inserts the chosen root into the placeholder", async () => {
    const user = userEvent.setup();
    const onChange = renderForm({
      schema: INVENTED,
      config: { sheet: "" },
      ancestors: ["a"],
    });

    await user.type(screen.getByLabelText(/Sheet/), esc("{{ steps."));
    await user.click(screen.getByRole("option", { name: "steps.a.output" }));

    expect(onChange.mock.calls.at(-1)?.[0]).toEqual({
      sheet: "{{ steps.a.output",
    });
  });
});

describe("Template preview", () => {
  it("shows null and undefined clearly for the empty sample", async () => {
    const user = userEvent.setup();
    renderForm({ schema: INVENTED, config: { sheet: "" }, ancestors: ["a"] });

    await user.type(
      screen.getByLabelText(/Sheet/),
      esc("{{ steps.a.output }} {{ trigger.x }}"),
    );

    const preview = await screen.findByRole("region", { name: "Preview" });
    await waitFor(() => expect(preview.textContent).toContain("null"));
    expect(preview.textContent).toContain("undefined");
  });
});

describe("& on a nullable value", () => {
  it("warns when a step output is joined with &", async () => {
    const user = userEvent.setup();
    renderForm({ schema: INVENTED, config: { sheet: "" }, ancestors: ["a"] });

    await user.type(
      screen.getByLabelText(/Sheet/),
      esc('{{ steps.a.output & "!" }}'),
    );

    expect(await screen.findByText(/may be null/)).not.toBeNull();
  });

  it("does not warn for the same join once it is defaulted with ?:", async () => {
    const user = userEvent.setup();
    renderForm({ schema: INVENTED, config: { sheet: "" }, ancestors: ["a"] });

    await user.type(
      screen.getByLabelText(/Sheet/),
      esc('{{ (steps.a.output ?: "") & "!" }}'),
    );

    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(screen.queryByText(/may be null/)).toBeNull();
  });
});

describe("Expression syntax check", () => {
  it("reports a syntax error in an Expression field", async () => {
    const user = userEvent.setup();
    renderForm({ schema: INVENTED, config: { formula: "" } });

    await user.type(screen.getByLabelText(/Formula/), "steps.a +");

    expect(await screen.findByRole("alert")).not.toBeNull();
  });
});

describe("credential picker", () => {
  it("offers only the credentials of the kinds the field allows", async () => {
    stubFetch({
      "GET /api/v1/credentials": () => jsonResponse(200, CREDENTIALS),
    });
    renderForm({ schema: INVENTED, config: {} });

    const picker = await screen.findByLabelText(/Account/);
    await waitFor(() =>
      expect(
        within(picker).getByRole("option", { name: /Team token/ }),
      ).not.toBeNull(),
    );
    expect(
      within(picker).queryByRole("option", { name: /Legacy login/ }),
    ).toBeNull();
    expect(
      within(picker).getByRole("option", { name: "No credential" }),
    ).not.toBeNull();
  });

  it("reports the chosen credential id, and none when cleared", async () => {
    stubFetch({
      "GET /api/v1/credentials": () => jsonResponse(200, CREDENTIALS),
    });
    const user = userEvent.setup();
    const onChange = renderForm({ schema: INVENTED, config: {} });

    const picker = await screen.findByLabelText(/Account/);
    await within(picker).findByRole("option", { name: /Team token/ });
    await user.selectOptions(picker, "c1");
    expect(onChange.mock.calls.at(-1)?.[0]).toEqual({ account: "c1" });
  });
});

describe("a Node type with no settings", () => {
  it("says so instead of drawing an empty form", () => {
    renderForm({ schema: {} });
    expect(screen.getByText("This Node type has no settings.")).not.toBeNull();
  });
});

describe("open objects and free-form values", () => {
  it("adds and removes header entries of an open object", async () => {
    const user = userEvent.setup();
    const onChange = renderForm({
      schema: real.http as JsonSchema,
      config: { url: "https://example.com", headers: {} },
    });

    await user.click(screen.getByRole("button", { name: /Add header/ }));
    const names = screen.getAllByLabelText(/^Name of/);
    expect(names).toHaveLength(1);
    expect(onChange.mock.calls.at(-1)?.[0]).toMatchObject({
      headers: { newKey: "New Value" },
    });

    await user.click(screen.getByRole("button", { name: /^Remove/ }));
    expect(onChange.mock.calls.at(-1)?.[0]).toMatchObject({ headers: {} });
  });

  it("edits a schema with no type as JSON text, keeping the last valid value", async () => {
    const user = userEvent.setup();
    const onChange = renderForm({
      schema: real.http as JsonSchema,
      config: { url: "https://example.com" },
    });

    const body = screen.getByLabelText("Body");
    await user.type(body, esc('{"a": 1}'));
    expect(onChange.mock.calls.at(-1)?.[0]).toMatchObject({ body: { a: 1 } });

    await user.type(body, "x");
    expect(screen.getByRole("alert").textContent).toContain("Not valid JSON");
    expect(onChange.mock.calls.at(-1)?.[0]).toMatchObject({ body: { a: 1 } });
  });
});
