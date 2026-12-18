import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../../api/queryClient";
import type { Draft, NodeTypeInfo, Workflow } from "../../api/types";
import { jsonResponse, stubFetch } from "../../test/fetchStub";
import type { LastRunStep } from "../seams";
import type { DraftStore } from "../store/draftStore";
import { EditorProvider, useEditor } from "../store/EditorProvider";
import { PanelSlot } from "./PanelSlot";

// The last Run comes from ticket 06; these tests hand the panel the data it would supply.
let lastRun: Record<string, LastRunStep> = {};
vi.mock("../runview/lastRun", () => ({
  useLastRunSteps: () => lastRun,
  useLastRunStep: (key: string | null) =>
    key === null ? undefined : lastRun[key],
}));

const CATALOG: NodeTypeInfo[] = [
  {
    type: "http",
    type_version: 1,
    ports: ["main"],
    expression_fields: ["/select"],
    config_schema: {
      type: "object",
      required: ["url"],
      properties: {
        url: { type: "string", title: "URL", "x-aw-widget": "template" },
        select: {
          type: "string",
          title: "Select",
          "x-aw-widget": "expression",
        },
        credential_id: {
          anyOf: [{ type: "string", format: "uuid" }, { type: "null" }],
          default: null,
          title: "Credential",
          "x-aw-widget": "credential",
          "x-aw-credential-kinds": ["bearer"],
        },
      },
    },
  },
  {
    type: "transform",
    type_version: 1,
    ports: ["main"],
    expression_fields: ["/expression"],
    config_schema: {},
  },
];

const DRAFT: Draft = {
  schema_version: 1,
  nodes: [
    {
      key: "a",
      type: "transform",
      type_version: 1,
      config: {},
      ui: { x: 0, y: 0 },
    },
    {
      key: "b",
      type: "http",
      type_version: 1,
      config: { url: "https://x.test" },
      ui: { x: 300, y: 0 },
    },
  ],
  edges: [{ id: "e1", from: "a", port: "main", to: "b" }],
};

const EMAIL_TYPE: NodeTypeInfo = {
  type: "email",
  type_version: 1,
  ports: ["main"],
  expression_fields: [],
  config_schema: {},
};

const WORKFLOW: Workflow = {
  id: "wf1",
  name: "Nightly sync",
  draft: DRAFT,
  draft_issues: [],
  enabled: false,
  archived_at: null,
  active_version_id: null,
  max_concurrent_runs: null,
  on_limit: "queue",
  run_timeout_s: null,
  created_at: "2026-12-06T00:00:00Z",
  updated_at: "2026-12-06T00:00:00Z",
};

const WORKFLOW_WITH_EMAIL: Workflow = {
  ...WORKFLOW,
  draft: {
    ...DRAFT,
    nodes: [
      ...DRAFT.nodes,
      {
        key: "mail",
        type: "email",
        type_version: 1,
        config: {},
        ui: { x: 0, y: 200 },
      },
    ],
  },
};

function step(key: string, extra: Partial<LastRunStep>): LastRunStep {
  return {
    nodeKey: key,
    runId: "r1",
    status: "succeeded",
    input: undefined,
    output: undefined,
    error: undefined,
    attempts: [],
    ...extra,
  };
}

const probe: { store: DraftStore | null } = { store: null };
function Probe() {
  probe.store = useEditor().store;
  return null;
}

function renderPanel(
  workflow: Workflow = WORKFLOW,
  catalog: NodeTypeInfo[] = CATALOG,
) {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <EditorProvider workflow={workflow} nodeTypes={catalog}>
          <Probe />
          <PanelSlot />
        </EditorProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const store = () => {
    if (!probe.store) throw new Error("store not ready");
    return probe.store;
  };
  return store;
}

function nodeConfig(store: DraftStore, key: string) {
  return store.getState().draft.nodes.find((node) => node.key === key);
}

beforeEach(() => {
  lastRun = {};
});

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("the node panel", () => {
  it("opens for the opened Node with Parameters and Settings tabs, and edits its config", async () => {
    stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const user = userEvent.setup();
    const store = renderPanel();
    expect(screen.queryByRole("dialog")).toBeNull();

    act(() => store().openNode("b"));

    const panel = await screen.findByRole("dialog");
    expect(within(panel).getByRole("tab", { name: "Parameters" })).toBeTruthy();
    expect(within(panel).getByRole("tab", { name: "Settings" })).toBeTruthy();
    expect(
      (within(panel).getByLabelText("Node name") as HTMLInputElement).value,
    ).toBe("b");

    const url = within(panel).getByLabelText(/URL/);
    await user.clear(url);
    await user.type(url, "https://y.test");

    expect(nodeConfig(store(), "b")?.config).toEqual({ url: "https://y.test" });
  });

  it("closes from the close action and from Delete, which removes the Node", async () => {
    stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const user = userEvent.setup();
    const store = renderPanel();
    act(() => store().openNode("b"));
    const panel = await screen.findByRole("dialog");

    await user.click(within(panel).getByRole("button", { name: "Close" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(store().getState().openedNodeKey).toBeNull();

    act(() => store().openNode("b"));
    await user.click(await screen.findByRole("button", { name: "Delete" }));
    expect(nodeConfig(store(), "b")).toBeUndefined();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("sets retries and the timeout on the Node from the Settings tab", async () => {
    stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const user = userEvent.setup();
    const store = renderPanel();
    act(() => store().openNode("b"));
    await user.click(await screen.findByRole("tab", { name: "Settings" }));

    await user.click(screen.getByRole("switch", { name: "Retry this node" }));
    expect(nodeConfig(store(), "b")?.retry).toEqual({
      max_attempts: 3,
      base_delay_s: 1,
      max_delay_s: 30,
    });
    const attempts = screen.getByLabelText("Max attempts");
    await user.clear(attempts);
    await user.type(attempts, "5");
    expect(nodeConfig(store(), "b")?.retry?.max_attempts).toBe(5);

    await user.type(screen.getByLabelText(/Seconds/), "20");
    expect(nodeConfig(store(), "b")?.timeout_s).toBe(20);

    await user.click(screen.getByRole("switch", { name: "Retry this node" }));
    expect(nodeConfig(store(), "b")?.retry).toBeUndefined();
  });

  it("creates a Credential from inside the Node, selects it, and keeps the panel open", async () => {
    let items = [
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
    ];
    const calls = stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items, next_cursor: null }),
      "GET /api/v1/credential-kinds": () =>
        jsonResponse(200, [
          {
            kind: "bearer",
            label: "Bearer",
            fields: [
              {
                name: "token",
                label: "Token",
                secret: true,
                required: true,
                type: "string",
                choices: [],
              },
            ],
          },
        ]),
      "POST /api/v1/credentials": () => {
        const created = {
          id: "c3",
          name: "Fresh",
          kind: "bearer",
          created_at: "",
          updated_at: "",
        };
        items = [created, ...items];
        return jsonResponse(201, created);
      },
    });
    const user = userEvent.setup();
    const store = renderPanel();
    act(() => store().openNode("b"));
    const panel = await screen.findByRole("dialog", { name: /Configure b/ });
    const picker = await within(panel).findByLabelText(/Credential/);
    await within(picker).findByRole("option", { name: /Team token/ });
    // Only compatible kinds are offered.
    expect(
      within(picker).queryByRole("option", { name: /Legacy login/ }),
    ).toBeNull();

    await user.click(within(panel).getByRole("button", { name: "Create new" }));
    const dialog = await screen.findByRole("dialog", {
      name: "New credential",
    });
    await user.type(within(dialog).getByLabelText("Name"), "Fresh");
    await user.type(within(dialog).getByLabelText("Token"), "abcd1234");
    await user.click(within(dialog).getByRole("button", { name: "Create" }));

    await waitFor(() =>
      expect(nodeConfig(store(), "b")?.config.credential_id).toBe("c3"),
    );
    expect(calls.some((call) => call.method === "POST")).toBe(true);
    // The Node panel is still there.
    expect(screen.getByRole("dialog", { name: /Configure b/ })).toBeTruthy();
    expect(store().getState().openedNodeKey).toBe("b");
  });

  it("marks an Email Step whose message was only logged, with a warning badge", async () => {
    stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const store = renderPanel(WORKFLOW_WITH_EMAIL, [...CATALOG, EMAIL_TYPE]);
    lastRun = {
      mail: step("mail", {
        output: {
          message_id: null,
          delivery: "logged",
          note: "No mail server is configured; the message was written to the server log only.",
        },
      }),
    };
    act(() => store().openNode("mail"));
    const panel = await screen.findByRole("dialog");

    const output = within(panel).getByRole("region", { name: "Output" });
    expect(within(output).getByText("Logged only, not sent")).toBeTruthy();
  });

  it("shows no logged-only badge for an Email Step that was delivered", async () => {
    stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const store = renderPanel(WORKFLOW_WITH_EMAIL, [...CATALOG, EMAIL_TYPE]);
    lastRun = {
      mail: step("mail", {
        output: { message_id: "<m-1@brevo>", delivery: "brevo" },
      }),
    };
    act(() => store().openNode("mail"));
    const panel = await screen.findByRole("dialog");

    const output = within(panel).getByRole("region", { name: "Output" });
    expect(within(output).getByText('"brevo"')).toBeTruthy();
    expect(within(panel).queryByText("Logged only, not sent")).toBeNull();
  });

  it("says there is no data yet when there is no Run", async () => {
    stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const store = renderPanel();
    act(() => store().openNode("b"));
    const panel = await screen.findByRole("dialog");

    expect(within(panel).getByText("No input data yet")).toBeTruthy();
    expect(within(panel).getByText("No output data yet")).toBeTruthy();
  });

  it("shows the last Run's input and output as collapsible JSON with copy", async () => {
    stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    lastRun = {
      a: step("a", { output: { items: [{ id: 1 }] } }),
      b: step("b", {
        input: { url: "https://x.test" },
        output: { status: 200, body: { ok: true } },
      }),
    };
    const user = userEvent.setup();
    const store = renderPanel();
    act(() => store().openNode("b"));
    const panel = await screen.findByRole("dialog");

    const output = within(panel).getByRole("region", { name: "Output" });
    expect(within(output).getByText("200")).toBeTruthy();
    expect(within(output).getByText("true")).toBeTruthy();
    // Collapse the nested object, hiding its field.
    await user.click(
      within(output).getByRole("button", { name: "Collapse body" }),
    );
    expect(within(output).queryByText("true")).toBeNull();

    await user.click(
      within(output).getByRole("button", { name: "Copy output" }),
    );
    expect(await navigator.clipboard.readText()).toBe(
      JSON.stringify({ status: 200, body: { ok: true } }, null, 2),
    );

    const input = within(panel).getByRole("region", { name: "Input" });
    expect(within(input).getByText('"https://x.test"')).toBeTruthy();
    // The upstream Node's output is another source for the Input pane.
    await user.selectOptions(within(input).getByLabelText("Input source"), "a");
    expect(within(input).getByText("items:")).toBeTruthy();
  });

  it("completes the fields of the last Run's real data", async () => {
    stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    lastRun = {
      a: step("a", { output: { items: [{ id: 1, name: "x" }], total: 3 } }),
    };
    const user = userEvent.setup();
    const store = renderPanel();
    act(() => store().openNode("b"));
    const url = await screen.findByLabelText(/URL/);

    await user.clear(url);
    await user.type(url, "{{{{ steps.a.output.");

    const list = await screen.findByRole("listbox", { name: "Suggestions" });
    expect(
      within(list)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["steps.a.output.items", "steps.a.output.total"]);
    await user.type(url, "items.");
    const deeper = await screen.findByRole("listbox", { name: "Suggestions" });
    expect(
      within(deeper)
        .getAllByRole("option")
        .map((o) => o.textContent),
    ).toEqual(["steps.a.output.items.id", "steps.a.output.items.name"]);
  });

  it("underlines an invalid Expression and shows the server's message", async () => {
    stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const store = renderPanel();
    act(() =>
      store().setIssues([
        {
          path: "/nodes/1/config/select",
          code: "expression_invalid",
          message: "Unexpected token near 'items.'",
          node_key: "b",
        },
      ]),
    );
    act(() => store().openNode("b"));

    const field = await screen.findByLabelText(/Select/);
    expect(field.getAttribute("aria-invalid")).toBe("true");
    expect((await screen.findByRole("alert")).textContent).toContain(
      "Unexpected token",
    );
  });
});
