import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../api/queryClient";
import type { Draft, NodeTypeInfo, Workflow } from "../api/types";
import { type FetchCall, jsonResponse, stubFetch } from "../test/fetchStub";
import { CanvasSlot } from "./canvas/CanvasSlot";
import { Editor } from "./Editor";
import { useLastRunStep, useLastRunSteps } from "./runview/lastRun";
import type { RunOverlay } from "./seams";
import type { DraftStore } from "./store/draftStore";
import {
  EditorProvider,
  useDisplayedGraph,
  useEditor,
} from "./store/EditorProvider";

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
      type: "condition",
      type_version: 1,
      config: {},
      ui: { x: 300, y: 0 },
    },
  ],
  edges: [{ id: "e1", from: "a", port: "main", to: "b" }],
};

function workflow(draft: Draft = DRAFT, name = "Nightly sync"): Workflow {
  return {
    id: "wf1",
    name,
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

function stubApi() {
  let stored = workflow();
  const calls = stubFetch({
    "GET /api/v1/workflows/wf1/body-updates": () => jsonResponse(200, []),
    "PATCH /api/v1/workflows/wf1": (call: FetchCall) => {
      const body = call.body as { draft?: Draft; name?: string };
      stored = {
        ...stored,
        draft: body.draft ?? stored.draft,
        name: body.name ?? stored.name,
      };
      return jsonResponse(200, stored);
    },
  });
  return calls;
}

function patches(calls: FetchCall[]) {
  return calls.filter((call) => call.method === "PATCH");
}

function wrap(children: React.ReactNode) {
  return (
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>{children}</MemoryRouter>
    </QueryClientProvider>
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});

/** Adds a Transform after a Node through its "+" and the picker (the way a person does). */
async function addTransformAfter(
  user: ReturnType<typeof userEvent.setup>,
  label: string,
) {
  await user.click(screen.getByRole("button", { name: label }));
  await user.click(await screen.findByRole("option", { name: /^Transform/ }));
}

describe("the editor skeleton", () => {
  it("has a top bar and the three slots, so each ticket fills its own", async () => {
    stubApi();
    const { container } = render(
      wrap(<Editor workflow={workflow()} nodeTypes={CATALOG} />),
    );

    expect(
      await screen.findByRole("heading", { name: "Nightly sync" }),
    ).toBeTruthy();
    for (const slot of ["top-bar", "canvas", "panel", "run-overlay"]) {
      expect(
        container.querySelector(`[data-slot="${slot}"]`),
        slot,
      ).not.toBeNull();
    }
  });

  it("undoes and redoes an added node from the top bar, saving each state", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    render(wrap(<Editor workflow={workflow()} nodeTypes={CATALOG} />));
    await screen.findByRole("heading", { name: "Nightly sync" });
    const undo = screen.getByRole("button", {
      name: "Undo",
    }) as HTMLButtonElement;
    const redo = screen.getByRole("button", {
      name: "Redo",
    }) as HTMLButtonElement;
    expect(undo.disabled).toBe(true);

    await addTransformAfter(user, "Add a step after b on true");
    expect(
      document.querySelector('[data-node-key="transform_1"]'),
    ).not.toBeNull();
    expect(undo.disabled).toBe(false);

    await user.click(undo);
    expect(document.querySelector('[data-node-key="transform_1"]')).toBeNull();
    expect(redo.disabled).toBe(false);

    await user.click(redo);
    expect(
      document.querySelector('[data-node-key="transform_1"]'),
    ).not.toBeNull();

    await waitFor(() => expect(patches(calls)).toHaveLength(1), {
      timeout: 3000,
    });
    const saved = (patches(calls)[0]?.body as { draft: Draft } | undefined)
      ?.draft;
    expect(saved).toBeDefined();
    expect(saved?.nodes.map((n) => n.key)).toEqual(["a", "b", "transform_1"]);
  });

  it("renames the Workflow from the top bar", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    render(wrap(<Editor workflow={workflow()} nodeTypes={CATALOG} />));

    await user.click(
      await screen.findByRole("button", { name: "Nightly sync" }),
    );
    const input = screen.getByRole("textbox", { name: "Workflow name" });
    await user.clear(input);
    await user.type(input, "Weekly digest{Enter}");

    await waitFor(() => expect(patches(calls)).toHaveLength(1));
    expect(patches(calls)[0]?.body).toEqual({ name: "Weekly digest" });
  });

  it("does not rename on Escape", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    render(wrap(<Editor workflow={workflow()} nodeTypes={CATALOG} />));

    await user.click(
      await screen.findByRole("button", { name: "Nightly sync" }),
    );
    await user.type(
      screen.getByRole("textbox", { name: "Workflow name" }),
      "x{Escape}",
    );

    expect(
      await screen.findByRole("heading", { name: "Nightly sync" }),
    ).toBeTruthy();
    expect(patches(calls)).toHaveLength(0);
  });

  it("saves a pending change when the editor is left", async () => {
    const calls = stubApi();
    const user = userEvent.setup();
    const { unmount } = render(
      wrap(<Editor workflow={workflow()} nodeTypes={CATALOG} />),
    );
    await screen.findByRole("heading", { name: "Nightly sync" });

    await addTransformAfter(user, "Add a step after b on true");
    expect(patches(calls)).toHaveLength(0);
    unmount();

    await waitFor(() => expect(patches(calls)).toHaveLength(1));
  });

  it("selecting a problem's Node from the Problems list selects it on the canvas", async () => {
    stubApi();
    const flawed: Workflow = {
      ...workflow(),
      draft_issues: [
        {
          path: "/nodes/1",
          code: "x",
          message: "Condition needs an expression",
          node_key: "b",
        },
      ],
    };
    const user = userEvent.setup();
    render(wrap(<Editor workflow={flawed} nodeTypes={CATALOG} />));

    const problems = await screen.findByRole("list", { name: "Problems" });
    await user.click(within(problems).getByRole("button", { name: "b" }));

    const inspector = await screen.findByLabelText("Selected node");
    expect(within(inspector).getByLabelText("Node key")).toHaveProperty(
      "value",
      "b",
    );
  });
});

/** Hands the test the store and shows what the canvas is told to display, to drive it like tickets 05 and 06 do. */
function Probe({ probe }: { probe: { store: DraftStore | null } }) {
  probe.store = useEditor().store;
  const { graph, readOnly } = useDisplayedGraph();
  return (
    <output data-testid="displayed">
      {graph.nodes.map((n) => n.key).join(",")}
      {readOnly ? " (read-only)" : ""}
    </output>
  );
}

function renderCanvas() {
  const probe: { store: DraftStore | null } = { store: null };
  render(
    wrap(
      <EditorProvider workflow={workflow()} nodeTypes={CATALOG}>
        <Probe probe={probe} />
        <div style={{ width: 800, height: 600 }}>
          <CanvasSlot />
        </div>
      </EditorProvider>,
    ),
  );
  const store = () => {
    if (!probe.store) throw new Error("store not ready");
    return probe.store;
  };
  return store;
}

describe("node tile status", () => {
  it("shows every Node as idle until a Run is shown", async () => {
    stubApi();
    renderCanvas();
    await waitFor(() =>
      expect(document.querySelector('[data-node-key="a"]')).not.toBeNull(),
    );

    expect(
      document
        .querySelector('[data-node-key="a"]')
        ?.getAttribute("data-status"),
    ).toBe("idle");
  });

  it("draws the status of each Node, with a label that is not only a colour, and the Edges a Run fired", async () => {
    stubApi();
    const store = renderCanvas();
    await waitFor(() =>
      expect(document.querySelector('[data-node-key="a"]')).not.toBeNull(),
    );
    const overlay: RunOverlay = {
      runId: "r1",
      nodes: { a: { status: "succeeded" }, b: { status: "failed" } },
      edges: { e1: "fired" },
    };

    act(() => store().setOverlay(overlay));

    const a = document.querySelector('[data-node-key="a"]') as HTMLElement;
    const b = document.querySelector('[data-node-key="b"]') as HTMLElement;
    // React Flow hides a node from assistive tech until it has measured it, which jsdom cannot do.
    expect(a.getAttribute("data-status")).toBe("succeeded");
    expect(within(a).getByLabelText("Succeeded")).toBeTruthy();
    expect(b.getAttribute("data-status")).toBe("failed");
    expect(within(b).getByLabelText("Failed")).toBeTruthy();
    await waitFor(() =>
      expect(document.querySelector('[data-id="e1"]')?.classList).toContain(
        "aw-edge--fired",
      ),
    );
  });

  it("clears the overlay when the Draft is edited", async () => {
    stubApi();
    const store = renderCanvas();
    await waitFor(() =>
      expect(document.querySelector('[data-node-key="a"]')).not.toBeNull(),
    );
    act(() =>
      store().setOverlay({
        runId: "r1",
        nodes: { a: { status: "running" } },
        edges: {},
      }),
    );
    expect(
      document
        .querySelector('[data-node-key="a"]')
        ?.getAttribute("data-status"),
    ).toBe("running");

    act(() =>
      store().commit({ ...DRAFT, nodes: DRAFT.nodes.slice(0, 1), edges: [] }),
    );

    await waitFor(() =>
      expect(
        document
          .querySelector('[data-node-key="a"]')
          ?.getAttribute("data-status"),
      ).toBe("idle"),
    );
    expect(store().getState().overlayClearedByEdit).toBe(true);
  });

  it("shows an overlay graph read-only instead of the Draft, for a past Run on its own Version", async () => {
    stubApi();
    const store = renderCanvas();
    await waitFor(() =>
      expect(document.querySelector('[data-node-key="a"]')).not.toBeNull(),
    );
    const older: Draft = {
      ...DRAFT,
      nodes: [DRAFT.nodes[0] as Draft["nodes"][number]],
      edges: [],
    };

    act(() =>
      store().setOverlay({ runId: "r0", nodes: {}, edges: {}, graph: older }),
    );

    expect(screen.getByTestId("displayed").textContent).toBe("a (read-only)");
    await waitFor(() =>
      expect(document.querySelector('[data-node-key="b"]')).toBeNull(),
    );
    // The Draft itself is untouched.
    expect(store().getState().draft.nodes).toHaveLength(2);
  });
});

function LastRunProbe() {
  const steps = useLastRunSteps();
  const step = useLastRunStep("a");
  return (
    <output>{`${Object.keys(steps).length}|${step === undefined ? "none" : "some"}`}</output>
  );
}

describe("the last Run hooks", () => {
  it("return nothing until ticket 06 supplies a Run", () => {
    render(<LastRunProbe />);
    expect(screen.getByRole("status").textContent).toBe("0|none");
  });
});
