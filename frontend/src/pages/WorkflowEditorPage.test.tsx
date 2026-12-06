import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ValidationIssue } from "../api/client";
import { createQueryClient } from "../api/queryClient";
import type { Account, Draft, NodeTypeInfo, Workflow } from "../api/types";
import realSchemas from "../editor/forms/fixtures/real-node-schemas.json";
import { routes } from "../routes";
import {
  type FetchCall,
  jsonResponse,
  problemResponse,
  stubFetch,
} from "../test/fetchStub";

const ACCOUNT: Account = {
  user: {
    id: "u1",
    email: "ada@example.com",
    email_verified: true,
    is_guest: false,
  },
  workspace: {
    id: "w1",
    name: "Ada Workspace",
    kind: "normal",
    last_activity_at: "2026-12-06T00:00:00Z",
  },
  role: "owner",
};

const CATALOG: NodeTypeInfo[] = [
  {
    type: "transform",
    type_version: 1,
    ports: ["main"],
    expression_fields: ["/expression"],
    config_schema: realSchemas.transform,
  },
  {
    type: "condition",
    type_version: 1,
    ports: ["true", "false"],
    expression_fields: ["/expression"],
    config_schema: {},
  },
  {
    type: "test.echo",
    type_version: 1,
    ports: ["main"],
    expression_fields: [],
    config_schema: {
      type: "object",
      properties: {
        message: {
          type: "string",
          title: "Message",
          "x-aw-widget": "template",
        },
      },
    },
  },
];

function workflow(draft: Draft): Workflow {
  return {
    id: "wf1",
    name: "Nightly sync",
    draft,
    enabled: false,
    archived_at: null,
    active_version_id: null,
    max_concurrent_runs: null,
    on_limit: "queue",
    run_timeout_s: null,
    created_at: "2026-12-06T00:00:00Z",
    updated_at: "2026-12-06T00:00:00Z",
  };
}

const DRAFT: Draft = {
  schema_version: 1,
  nodes: [
    {
      key: "a",
      type: "transform",
      type_version: 1,
      config: { expression: "trigger.x" },
      ui: { x: 0, y: 0 },
    },
    {
      key: "b",
      type: "test.echo",
      type_version: 1,
      config: { message: "got {{ steps.a.output }}" },
      ui: { x: 300, y: 0 },
    },
    {
      key: "c",
      type: "condition",
      type_version: 1,
      config: { expression: "steps.a.ok" },
      ui: { x: 300, y: 200 },
    },
  ],
  edges: [{ id: "e1", from: "a", port: "main", to: "b" }],
};

function renderEditor() {
  const router = createMemoryRouter(routes, {
    initialEntries: ["/workflows/wf1/edit"],
  });
  render(
    <QueryClientProvider client={createQueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

/** Stubs the editor's routes. `publish` decides what publishing answers. */
function stubEditor(options: {
  draft?: Draft;
  /** The issues the stored Draft has when the editor opens. */
  draftIssues?: ValidationIssue[];
  /** The issues the server reports when a save stores this Draft. */
  saveIssues?: (draft: Draft) => ValidationIssue[];
  publish?: () => Response;
  /** What the Body updates read answers with. */
  bodyUpdates?: unknown[];
}) {
  let stored = workflow(options.draft ?? DRAFT);
  let storedIssues = options.draftIssues ?? [];
  const calls = stubFetch({
    "GET /api/v1/auth/me": () => jsonResponse(200, ACCOUNT),
    "GET /api/v1/node-types": () => jsonResponse(200, CATALOG),
    "GET /api/v1/workflows/wf1": () =>
      jsonResponse(200, { ...stored, draft_issues: storedIssues }),
    "GET /api/v1/workflows/wf1/body-updates": () =>
      jsonResponse(200, options.bodyUpdates ?? []),
    "PATCH /api/v1/workflows/wf1": (call: FetchCall) => {
      stored = { ...stored, draft: call.body as Draft };
      storedIssues = options.saveIssues?.(stored.draft) ?? [];
      return jsonResponse(200, { ...stored, draft_issues: storedIssues });
    },
    "POST /api/v1/workflows/wf1/publish":
      options.publish ?? (() => jsonResponse(201, { id: "v1", version_no: 1 })),
  });
  return calls;
}

/**
 * Selects a Node by clicking its card. The events carry a view, which React Flow's drag handler
 * needs; user-event's pointer events do not, so they are not used for this.
 */
function selectNode(key: string) {
  const target = document.querySelector(
    `[data-node-key="${key}"] .aw-node__title`,
  );
  if (!target) throw new Error(`No node card for ${key}`);
  act(() => {
    for (const type of [
      "pointerdown",
      "mousedown",
      "pointerup",
      "mouseup",
      "click",
    ]) {
      const event = new MouseEvent(type, {
        bubbles: true,
        cancelable: true,
        button: 0,
      });
      Object.defineProperty(event, "view", { value: window });
      target.dispatchEvent(event);
    }
  });
}

function patches(calls: FetchCall[]): Draft[] {
  return calls
    .filter((call) => call.method === "PATCH")
    .map((call) => (call.body as { draft: Draft }).draft);
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("editor canvas", () => {
  it("draws a node for each Node and an edge between the drawn ports", async () => {
    stubEditor({});
    renderEditor();

    await screen.findByRole("heading", { name: "Nightly sync" });

    expect(document.querySelector('[data-node-key="a"]')).not.toBeNull();
    expect(document.querySelector('[data-node-key="b"]')).not.toBeNull();
    expect(document.querySelector('[data-node-key="c"]')).not.toBeNull();
    // A condition has two output ports and the error port. Each one is a handle.
    expect(
      document.querySelector('[data-nodeid="c"][data-handleid="true"]'),
    ).not.toBeNull();
    expect(
      document.querySelector('[data-nodeid="c"][data-handleid="false"]'),
    ).not.toBeNull();
    expect(
      document.querySelector('[data-nodeid="c"][data-handleid="error"]'),
    ).not.toBeNull();
    expect(document.querySelector('[data-id="e1"]')).not.toBeNull();
  });
});

describe("autosave", () => {
  it("saves an added node to the Draft after the quiet period", async () => {
    const calls = stubEditor({});
    const user = userEvent.setup();
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    await user.click(screen.getByRole("button", { name: "Add node" }));

    await waitFor(() => expect(patches(calls)).toHaveLength(1), {
      timeout: 3000,
    });
    const [saved] = patches(calls);
    expect(saved?.nodes.map((n) => n.key)).toEqual([
      "a",
      "b",
      "c",
      "transform_1",
    ]);
    expect(
      calls
        .filter((c) => c.method === "PATCH")[0]
        ?.headers.get("X-Requested-With"),
    ).toBe("fetch");
    expect(await screen.findByText("All changes saved")).toBeTruthy();
  });
});

const CYCLE_ISSUE: ValidationIssue = {
  path: "/nodes/1/config/message",
  code: "template_unknown_step",
  message: "steps.zz is not an ancestor",
  node_key: "b",
};

describe("problems in a saved Draft", () => {
  it("saves a Draft with problems and says how many it has, with the Node highlighted", async () => {
    const calls = stubEditor({ saveIssues: () => [CYCLE_ISSUE] });
    const user = userEvent.setup();
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    await user.click(screen.getByRole("button", { name: "Add node" }));

    expect(
      await screen.findByText("Saved, 1 problem", {}, { timeout: 3000 }),
    ).toBeTruthy();
    expect(patches(calls)).toHaveLength(1);
    expect(document.querySelector('[data-node-key="b"]')?.classList).toContain(
      "aw-node--error",
    );
    const problems = screen.getByRole("list", { name: "Problems" });
    expect(
      within(problems).getByText(/steps.zz is not an ancestor/),
    ).toBeTruthy();
  });

  it("shows the stored problems when the editor opens, so nothing is lost on reload", async () => {
    stubEditor({ draftIssues: [CYCLE_ISSUE] });
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    await waitFor(() =>
      expect(
        document.querySelector('[data-node-key="b"]')?.classList,
      ).toContain("aw-node--error"),
    );
    const problems = screen.getByRole("list", { name: "Problems" });
    expect(problems.textContent).toContain("steps.zz is not an ancestor");
  });

  it("says a Draft is saved when it has no problems", async () => {
    stubEditor({});
    const user = userEvent.setup();
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    await user.click(screen.getByRole("button", { name: "Add node" }));

    expect(
      await screen.findByText("All changes saved", {}, { timeout: 3000 }),
    ).toBeTruthy();
  });
});

describe("publish", () => {
  it("saves the pending Draft first, then highlights the Nodes and Edges the server names", async () => {
    const calls = stubEditor({
      publish: () =>
        problemResponse(422, "graph_invalid", "The workflow draft is invalid", {
          errors: [
            {
              path: "/nodes/1/config/message",
              code: "template_unknown_step",
              message: "steps.zz is not an ancestor",
              node_key: "b",
            },
            {
              path: "/edges/0/port",
              code: "invalid_port",
              message: "Port main is not on this node",
              edge_id: "e1",
            },
          ],
        }),
    });
    const user = userEvent.setup();
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    // A change that is still waiting for its quiet period when Publish is pressed.
    await user.click(screen.getByRole("button", { name: "Add node" }));
    await user.click(screen.getByRole("button", { name: "Publish" }));

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The workflow draft is invalid");

    const problems = screen.getByRole("list", { name: "Problems" });
    expect(
      within(problems).getByText(/steps.zz is not an ancestor/),
    ).toBeTruthy();
    expect(
      within(problems).getByText(/Port main is not on this node/),
    ).toBeTruthy();

    expect(document.querySelector('[data-node-key="b"]')?.classList).toContain(
      "aw-node--error",
    );
    expect(
      document.querySelector('[data-node-key="a"]')?.classList,
    ).not.toContain("aw-node--error");
    expect(document.querySelector('[data-id="e1"]')?.classList).toContain(
      "aw-edge--error",
    );

    const order = calls
      .filter((c) => c.method === "PATCH" || c.method === "POST")
      .map((c) => c.method);
    expect(order).toEqual(["PATCH", "POST"]);
  });

  it("reports the new version when publish succeeds", async () => {
    stubEditor({});
    const user = userEvent.setup();
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    await user.click(screen.getByRole("button", { name: "Publish" }));

    expect(await screen.findByText("Published version 1.")).toBeTruthy();
  });
});

describe("renaming a Node key", () => {
  it("rewrites Template and JSONata references in the autosaved Draft", async () => {
    const calls = stubEditor({});
    const user = userEvent.setup();
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    selectNode("a");

    const inspector = screen.getByLabelText("Selected node");
    const keyInput = within(inspector).getByLabelText("Node key");
    await user.clear(keyInput);
    await user.type(keyInput, "fetch");
    await user.click(
      within(inspector).getByRole("button", { name: "Rename key" }),
    );

    await waitFor(() => expect(patches(calls)).toHaveLength(1), {
      timeout: 3000,
    });
    const [saved] = patches(calls);
    expect(saved?.nodes.map((n) => n.key)).toEqual(["fetch", "b", "c"]);
    expect(saved?.nodes.find((n) => n.key === "b")?.config).toEqual({
      message: "got {{ steps.fetch.output }}",
    });
    expect(saved?.nodes.find((n) => n.key === "c")?.config).toEqual({
      expression: "steps.fetch.ok",
    });
    expect(saved?.edges).toEqual([
      { id: "e1", from: "fetch", port: "main", to: "b" },
    ]);
  });

  it("refuses a key that is already used, and changes nothing", async () => {
    const calls = stubEditor({});
    const user = userEvent.setup();
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    selectNode("a");
    const inspector = screen.getByLabelText("Selected node");
    const keyInput = within(inspector).getByLabelText("Node key");
    await user.clear(keyInput);
    await user.type(keyInput, "b");
    await user.click(
      within(inspector).getByRole("button", { name: "Rename key" }),
    );

    expect(await within(inspector).findByRole("alert")).toBeTruthy();
    expect(within(inspector).getByRole("alert").textContent).toContain(
      "already called b",
    );
    expect(patches(calls)).toHaveLength(0);
  });
});

describe("config forms", () => {
  it("saves an edit to a Node's config field after the quiet period", async () => {
    const calls = stubEditor({});
    const user = userEvent.setup();
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    selectNode("a");
    const expression = await screen.findByLabelText(/Expression/);
    await user.clear(expression);
    await user.type(expression, "trigger.y");

    await waitFor(() => expect(patches(calls).length).toBeGreaterThan(0), {
      timeout: 3000,
    });
    const saved = patches(calls).at(-1);
    expect(saved?.nodes.find((n) => n.key === "a")?.config).toEqual({
      expression: "trigger.y",
    });
    expect(saved?.nodes.find((n) => n.key === "a")?.ui).toEqual({ x: 0, y: 0 });
  });

  it("does not save anything just by selecting a Node whose form has defaults", async () => {
    const calls = stubEditor({});
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    selectNode("a");
    await screen.findByLabelText(/Expression/);
    await new Promise((resolve) => setTimeout(resolve, 1200));

    expect(patches(calls)).toHaveLength(0);
  });

  it("autocompletes only the selected Node's ancestors", async () => {
    stubEditor({});
    const user = userEvent.setup();
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    selectNode("b");
    const message = await screen.findByLabelText(/Message/);
    await user.type(message, "{{{{ steps.");

    const list = await screen.findByRole("listbox", { name: "Suggestions" });
    const options = within(list).getAllByRole("option");
    expect(options.map((o) => o.textContent)).toEqual(["steps.a.output"]);
  });

  it("shows an unknown Node type without a form, and says so", async () => {
    stubEditor({
      draft: {
        ...DRAFT,
        nodes: [
          ...DRAFT.nodes,
          { key: "x", type: "gone.type", type_version: 3, config: { a: 1 } },
        ],
      },
    });
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    selectNode("x");

    expect(
      await screen.findByText(/this type is not available on the server/),
    ).toBeTruthy();
    expect(screen.queryByLabelText(/Expression/)).toBeNull();
  });
});

describe("continue on error", () => {
  it("adds a node of the chosen type and draws the error Edge to it", async () => {
    const calls = stubEditor({});
    const user = userEvent.setup();
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    selectNode("a");
    await user.click(
      await screen.findByRole("button", { name: "Continue on error" }),
    );

    await waitFor(() => expect(patches(calls)).toHaveLength(1), {
      timeout: 3000,
    });
    const [saved] = patches(calls);
    expect(saved?.nodes.map((n) => n.key)).toContain("transform_1");
    expect(saved?.edges).toContainEqual({
      id: expect.any(String),
      from: "a",
      port: "error",
      to: "transform_1",
    });
  });

  it("is unavailable once the Node already continues on error", async () => {
    stubEditor({
      draft: {
        ...DRAFT,
        edges: [
          ...DRAFT.edges,
          { id: "e9", from: "a", port: "error", to: "c" },
        ],
      },
    });
    renderEditor();
    await screen.findByRole("heading", { name: "Nightly sync" });

    selectNode("a");

    const button = await screen.findByRole("button", {
      name: "Continue on error",
    });
    expect((button as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("Body Workflow banner in the editor", () => {
  it("names a Body Workflow whose newer version a publish would pick up", async () => {
    stubEditor({
      bodyUpdates: [
        {
          workflow_id: "b1",
          name: "Enrich customer",
          pinned_version_no: 1,
          active_version_no: 2,
        },
      ],
    });
    renderEditor();

    const message = await screen.findByText(
      /A Body Workflow has a newer version/,
    );
    expect(message.closest('[role="status"]')?.textContent).toContain(
      "Enrich customer",
    );
  });
});
