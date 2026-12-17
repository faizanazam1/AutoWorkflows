import { QueryClientProvider } from "@tanstack/react-query";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../../api/queryClient";
import type { Draft, NodeTypeInfo, Workflow } from "../../api/types";
import { jsonResponse, stubFetch } from "../../test/fetchStub";
import { EditorShortcuts } from "../history/EditorShortcuts";
import type { DraftStore } from "../store/draftStore";
import { EditorProvider, useEditor } from "../store/EditorProvider";
import { CanvasSlot } from "./CanvasSlot";

const CATALOG: NodeTypeInfo[] = [
  {
    type: "transform",
    type_version: 1,
    ports: ["main"],
    expression_fields: ["/expression"],
    config_schema: {},
  },
  {
    type: "condition",
    type_version: 1,
    ports: ["true", "false"],
    expression_fields: ["/expression"],
    config_schema: {},
  },
  {
    type: "http",
    type_version: 1,
    ports: ["main"],
    expression_fields: [],
    config_schema: {},
  },
  {
    type: "brand_new",
    type_version: 1,
    ports: ["main"],
    expression_fields: [],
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
      config: { expression: "trigger.x" },
      ui: { x: 0, y: 0 },
    },
    {
      key: "b",
      type: "transform",
      type_version: 1,
      config: { expression: "steps.a.output" },
      ui: { x: 400, y: 0 },
    },
    {
      key: "c",
      type: "condition",
      type_version: 1,
      config: {},
      ui: { x: 800, y: 0 },
    },
  ],
  edges: [{ id: "e1", from: "a", port: "main", to: "b" }],
};

function workflow(draft: Draft): Workflow {
  return {
    id: "wf1",
    name: "Nightly sync",
    draft,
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
}

function StoreProbe({ probe }: { probe: { store: DraftStore | null } }) {
  probe.store = useEditor().store;
  return null;
}

async function renderEditor(draft: Draft = DRAFT) {
  stubFetch({
    "PATCH /api/v1/workflows/wf1": () => jsonResponse(200, workflow(draft)),
  });
  const probe: { store: DraftStore | null } = { store: null };
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <EditorProvider workflow={workflow(draft)} nodeTypes={CATALOG}>
          <StoreProbe probe={probe} />
          <div style={{ width: 1000, height: 600 }}>
            <CanvasSlot />
          </div>
          <EditorShortcuts />
        </EditorProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const store = () => {
    if (!probe.store) throw new Error("store not ready");
    return probe.store;
  };
  // React Flow hides a tile from assistive tech until it has measured it.
  if (draft.nodes.length > 0) {
    await screen.findAllByRole("button", {
      name: /^Add (a step|an error path) after /,
    });
  }
  return { store, user: userEvent.setup() };
}

const keys = (store: DraftStore) =>
  store.getState().draft.nodes.map((node) => node.key);
const edges = (store: DraftStore) =>
  store
    .getState()
    .draft.edges.map((e) => `${e.from}.${e.port}>${e.to}`)
    .sort();

async function pick(user: ReturnType<typeof userEvent.setup>, name: RegExp) {
  await user.click(await screen.findByRole("option", { name }));
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe("adding a Node with the plus", () => {
  it("opens the picker from a port, connects the new Node there and selects it", async () => {
    const { store, user } = await renderEditor();

    await user.click(
      screen.getByRole("button", { name: "Add a step after b" }),
    );
    const drawer = await screen.findByRole("dialog", { name: "Add a step" });
    await user.type(within(drawer).getByRole("combobox"), "http");
    await pick(user, /^HTTP/);

    expect(keys(store())).toEqual(["a", "b", "c", "http_1"]);
    expect(edges(store())).toEqual(["a.main>b", "b.main>http_1"]);
    expect(store().getState().selection.nodeKeys).toEqual(["http_1"]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("lists the server's Node types by category, with a new type appearing by itself", async () => {
    const { user } = await renderEditor();

    await user.click(screen.getByRole("button", { name: "Add a step" }));

    const drawer = await screen.findByRole("dialog", { name: "Add a step" });
    for (const heading of ["Flow", "Data", "Network", "Other"]) {
      expect(within(drawer).getByText(heading)).toBeTruthy();
    }
    expect(
      within(drawer).getByRole("option", { name: /^brand_new/ }),
    ).toBeTruthy();
    expect(
      within(drawer).getByText("Branch on a true or false Expression."),
    ).toBeTruthy();
  });

  it("labels the ports of a Condition and puts a plus on each free one", async () => {
    await renderEditor();

    const tile = document.querySelector('[data-node-key="c"]') as HTMLElement;
    expect(within(tile).getByText("true")).toBeTruthy();
    expect(within(tile).getByText("false")).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Add a step after c on true" }),
    ).toBeTruthy();
    expect(
      screen.getByRole("button", { name: "Add a step after c on false" }),
    ).toBeTruthy();
    // a has an Edge on its main port, so no plus there; the error port is separate.
    expect(
      screen.queryByRole("button", { name: "Add a step after a" }),
    ).toBeNull();
  });

  it("inserts a Node in the middle of an Edge, splitting it in two", async () => {
    const { store, user } = await renderEditor();

    await user.click(
      screen.getByRole("button", { name: "Insert a step between a and b" }),
    );
    await pick(user, /^Condition/);

    expect(keys(store())).toEqual(["a", "b", "c", "condition_1"]);
    expect(edges(store())).toEqual([
      "a.main>condition_1",
      "condition_1.true>b",
    ]);
    expect(store().getState().selection.nodeKeys).toEqual(["condition_1"]);
  });

  it("makes the error port's plus the continue-on-error shortcut", async () => {
    const { store, user } = await renderEditor();

    await user.click(
      screen.getByRole("button", { name: "Add an error path after b" }),
    );
    await pick(user, /^HTTP/);

    expect(edges(store())).toEqual(["a.main>b", "b.error>http_1"]);
  });

  it("offers a plus on an empty canvas", async () => {
    const empty: Draft = { schema_version: 1, nodes: [], edges: [] };
    const { store, user } = await renderEditor(empty);

    await user.click(screen.getByRole("button", { name: "Add first step" }));
    await pick(user, /^Transform/);

    expect(keys(store())).toEqual(["transform_1"]);
    expect(store().getState().draft.edges).toEqual([]);
  });

  it("no longer has the old node type dropdown or Add node button", async () => {
    await renderEditor();

    expect(screen.queryByRole("button", { name: "Add node" })).toBeNull();
    expect(screen.queryByLabelText("Node type")).toBeNull();
  });
});

describe("undo and redo", () => {
  it("restores a deleted Node and its Edges, and redoes the delete, from the keyboard", async () => {
    const { store, user } = await renderEditor();
    store().selectNode("b");

    await user.keyboard("{Delete}");
    expect(keys(store())).toEqual(["a", "c"]);
    expect(store().getState().draft.edges).toEqual([]);

    await user.keyboard("{Control>}z{/Control}");
    expect(keys(store())).toEqual(["a", "b", "c"]);
    expect(edges(store())).toEqual(["a.main>b"]);

    await user.keyboard("{Control>}{Shift>}z{/Shift}{/Control}");
    expect(keys(store())).toEqual(["a", "c"]);
  });

  it("opens a focused Node with Enter, as a double-click does", async () => {
    const { store, user } = await renderEditor();
    const wrapper = document.querySelector<HTMLElement>(
      '.react-flow__node[data-id="b"]',
    );
    expect(wrapper).not.toBeNull();
    wrapper?.focus();

    await user.keyboard("{Enter}");

    expect(store().getState().openedNodeKey).toBe("b");
  });

  it("counts a grouped drag as one step", async () => {
    const { store } = await renderEditor();
    const s = store();
    s.beginGroup();
    for (const x of [10, 20, 30]) {
      s.commit({
        ...s.getState().draft,
        nodes: s
          .getState()
          .draft.nodes.map((n) =>
            n.key === "a" ? { ...n, ui: { x, y: 0 } } : n,
          ),
      });
    }
    s.endGroup();

    s.undo();
    expect(s.getState().draft.nodes[0]?.ui).toEqual({ x: 0, y: 0 });
    expect(s.getState().canUndo).toBe(false);
  });
});

function clipboard(initial = "") {
  let text = initial;
  return {
    data: {
      setData: (_type: string, value: string) => {
        text = value;
      },
      getData: () => text,
    },
    read: () => text,
  };
}

describe("copy, cut, paste and duplicate", () => {
  it("copies Nodes and the Edges between them, then pastes with fresh keys and rewritten Templates", async () => {
    const { store } = await renderEditor();
    store().select({ nodeKeys: ["a", "b"] });
    const board = clipboard();

    fireEvent.copy(document.body, { clipboardData: board.data });
    fireEvent.paste(document.body, { clipboardData: board.data });

    expect(keys(store())).toEqual(["a", "b", "c", "a_1", "b_1"]);
    expect(edges(store())).toEqual(["a.main>b", "a_1.main>b_1"]);
    const pasted = store()
      .getState()
      .draft.nodes.find((n) => n.key === "b_1");
    expect(pasted?.config).toEqual({ expression: "steps.a_1.output" });
    expect(store().getState().selection.nodeKeys).toEqual(["a_1", "b_1"]);
  });

  it("pastes into another Workflow's editor through the clipboard text", async () => {
    const first = await renderEditor();
    first.store().select({ nodeKeys: ["a", "b"] });
    const board = clipboard();
    fireEvent.copy(document.body, { clipboardData: board.data });
    cleanup();

    const other: Draft = {
      schema_version: 1,
      nodes: [
        {
          key: "a",
          type: "http",
          type_version: 1,
          config: {},
          ui: { x: 0, y: 0 },
        },
      ],
      edges: [],
    };
    const second = await renderEditor(other);
    fireEvent.paste(document.body, { clipboardData: board.data });

    // `a` is taken in this Workflow, so the copy is renamed; `b` is free and keeps its key.
    expect(keys(second.store())).toEqual(["a", "a_1", "b"]);
    expect(edges(second.store())).toEqual(["a_1.main>b"]);
    expect(
      second
        .store()
        .getState()
        .draft.nodes.find((n) => n.key === "b")?.config,
    ).toEqual({ expression: "steps.a_1.output" });
  });

  it("keeps Templates that point at Nodes that were not copied", async () => {
    const empty: Draft = { schema_version: 1, nodes: [], edges: [] };
    const { store } = await renderEditor(empty);
    const board = clipboard(
      JSON.stringify({
        kind: "autoworkflows/nodes",
        version: 1,
        nodes: [
          {
            key: "b",
            type: "transform",
            type_version: 1,
            config: { expression: "steps.a.output" },
            ui: { x: 0, y: 0 },
          },
        ],
        edges: [],
      }),
    );

    fireEvent.paste(document.body, { clipboardData: board.data });

    expect(keys(store())).toEqual(["b"]);
    expect(store().getState().draft.nodes[0]?.config).toEqual({
      expression: "steps.a.output",
    });
  });

  it("cuts: copies and removes the selection in one step", async () => {
    const { store } = await renderEditor();
    store().select({ nodeKeys: ["c"] });
    const board = clipboard();

    fireEvent.cut(document.body, { clipboardData: board.data });

    expect(keys(store())).toEqual(["a", "b"]);
    expect(board.read()).toContain('"key":"c"');
    store().undo();
    expect(keys(store())).toEqual(["a", "b", "c"]);
  });

  it("ignores pasted text that is not Nodes", async () => {
    const { store } = await renderEditor();
    fireEvent.paste(document.body, { clipboardData: clipboard("hello").data });
    expect(keys(store())).toEqual(["a", "b", "c"]);
  });

  it("duplicates the selection with Ctrl+D, offset from the original", async () => {
    const { store, user } = await renderEditor();
    store().select({ nodeKeys: ["c"] });

    await user.keyboard("{Control>}d{/Control}");

    expect(keys(store())).toEqual(["a", "b", "c", "c_1"]);
    expect(store().getState().draft.nodes.at(-1)?.ui).toEqual({
      x: 840,
      y: 40,
    });
  });
});

describe("keyboard shortcuts", () => {
  it("opens the cheat sheet with ?, and from the toolbar button", async () => {
    const { user } = await renderEditor();

    await user.keyboard("?");
    expect(
      await screen.findByRole("dialog", { name: "Keyboard shortcuts" }),
    ).toBeTruthy();
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    await user.click(
      screen.getByRole("button", { name: "Keyboard shortcuts" }),
    );
    expect(
      await screen.findByRole("dialog", { name: "Keyboard shortcuts" }),
    ).toBeTruthy();
  });

  it("selects everything with Ctrl+A and opens the picker for the selected Node with N", async () => {
    const { store, user } = await renderEditor();

    await user.keyboard("{Control>}a{/Control}");
    expect(store().getState().selection.nodeKeys).toEqual(["a", "b", "c"]);

    store().selectNode("c");
    await user.keyboard("n");
    await pick(user, /^Transform/);
    expect(edges(store())).toContain("c.true>transform_1");
  });

  it("does not act on keys typed in a text field", async () => {
    const { store, user } = await renderEditor();
    store().selectNode("b");
    const input = document.createElement("input");
    document.body.append(input);
    input.focus();

    await user.keyboard("{Delete}");

    expect(keys(store())).toEqual(["a", "b", "c"]);
    input.remove();
  });

  it("tidies up on request, in one undo step, so tiles do not overlap", async () => {
    const piled: Draft = {
      ...DRAFT,
      nodes: DRAFT.nodes.map((n) => ({ ...n, ui: { x: 0, y: 0 } })),
    };
    const { store, user } = await renderEditor(piled);

    await user.click(screen.getByRole("button", { name: "Tidy up" }));

    const xs = store()
      .getState()
      .draft.nodes.map((n) => n.ui?.x);
    expect(xs[1]).toBeGreaterThan(xs[0] as number);
    store().undo();
    expect(
      store()
        .getState()
        .draft.nodes.map((n) => n.ui?.x),
    ).toEqual([0, 0, 0]);
  });
});
