import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ValidationIssue } from "../../api/client";
import { runTimelineKey } from "../../api/queries/runs";
import { createQueryClient } from "../../api/queryClient";
import type { RunDetail, RunStepDetail } from "../../api/runs";
import type { Draft, NodeTypeInfo, RunEvent, Workflow } from "../../api/types";
import { TooltipProvider } from "../../components/ui/tooltip";
import { FakeEventSource } from "../../test/eventSource";
import {
  type FetchCall,
  jsonResponse,
  problemResponse,
  stubFetch,
} from "../../test/fetchStub";
import { EditorSkeleton } from "../EditorSkeleton";
import type { DraftStore } from "../store/draftStore";
import { EditorProvider, useEditor } from "../store/EditorProvider";
import { useLastRunStep, useLastRunSteps } from "./lastRun";

const CATALOG: NodeTypeInfo[] = [
  {
    type: "transform",
    type_version: 1,
    ports: ["main"],
    expression_fields: [],
    config_schema: {},
  },
  {
    type: "condition",
    type_version: 1,
    ports: ["true", "false"],
    expression_fields: [],
    config_schema: {},
  },
];

function node(key: string, type: string, x: number, y: number) {
  return {
    key,
    type,
    type_version: 1,
    config: {},
    ui: { x, y },
  };
}

/** a -> cond -> (true) yes, (false) no, and an error Edge from a to handler. */
const DRAFT: Draft = {
  schema_version: 1,
  nodes: [
    node("a", "transform", 0, 100),
    node("cond", "condition", 250, 100),
    node("yes", "transform", 500, 0),
    node("no", "transform", 500, 200),
    node("handler", "transform", 250, 300),
  ],
  edges: [
    { id: "e1", from: "a", port: "main", to: "cond" },
    { id: "e2", from: "cond", port: "true", to: "yes" },
    { id: "e3", from: "cond", port: "false", to: "no" },
    { id: "e4", from: "a", port: "error", to: "handler" },
  ],
};

function workflow(draft: Draft = DRAFT): Workflow {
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

function run(overrides: Partial<RunDetail> = {}): RunDetail {
  return {
    id: "r1",
    workflow_id: "wf1",
    workflow_version_id: "v-test",
    status: "running",
    failure_reason: null,
    trigger_kind: "test",
    trigger_payload: {},
    lineage_id: "lin-r1",
    replay_of_run_id: null,
    rerun_of_run_id: null,
    created_at: "2026-12-06T00:00:00Z",
    started_at: "2026-12-06T00:00:00Z",
    finished_at: null,
    pending_steps: 1,
    ...overrides,
  };
}

function step(
  overrides: Partial<RunStepDetail> & Pick<RunStepDetail, "id" | "node_key">,
): RunStepDetail {
  return {
    node_type: "transform",
    status: "succeeded",
    attempt: 1,
    input: null,
    output: null,
    error: null,
    emitted_port: null,
    handled: false,
    started_at: null,
    finished_at: null,
    edge_states: {},
    ...overrides,
  };
}

function event(
  seq: number,
  kind: RunEvent["kind"],
  data: Record<string, unknown>,
  stepId: string | null = null,
  nodeKey: string | null = null,
): RunEvent {
  return {
    seq,
    kind,
    step_id: stepId,
    node_key: nodeKey,
    attempt: null,
    data,
    created_at: "2026-12-06T00:00:00Z",
  };
}

/** What the stubbed API answers with now. Tests change it to show what a later re-read sees. */
let current: { run: RunDetail; steps: RunStepDetail[] };

function stubApi(
  extra: Record<string, (call: FetchCall) => Response | Promise<Response>> = {},
) {
  return stubFetch({
    "GET /api/v1/workflows/wf1/body-updates": () => jsonResponse(200, []),
    "GET /api/v1/workflows/wf1/runs": () =>
      jsonResponse(200, { items: [], next_cursor: null }),
    "POST /api/v1/workflows/wf1/test-runs": () =>
      jsonResponse(201, current.run),
    "GET /api/v1/runs/r1": () => jsonResponse(200, current.run),
    "GET /api/v1/runs/r1/steps": () =>
      jsonResponse(200, { items: current.steps, next_cursor: null }),
    ...extra,
  });
}

let storeRef: DraftStore | null = null;
function StoreProbe() {
  storeRef = useEditor().store;
  return null;
}
function store(): DraftStore {
  if (storeRef === null) throw new Error("the editor is not rendered");
  return storeRef;
}

function renderEditor(draft: Draft = DRAFT) {
  const client = createQueryClient();
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <TooltipProvider>
          <EditorProvider workflow={workflow(draft)} nodeTypes={CATALOG}>
            <StoreProbe />
            <EditorSkeleton />
          </EditorProvider>
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return client;
}

function tile(key: string): HTMLElement {
  const found = document.querySelector<HTMLElement>(`[data-node-key="${key}"]`);
  if (found === null) throw new Error(`no tile for ${key}`);
  return found;
}

function edgeClasses(id: string): DOMTokenList | undefined {
  return document.querySelector(`[data-id="${id}"]`)?.classList;
}

function stream(): FakeEventSource {
  const source = FakeEventSource.instances.at(-1);
  if (source === undefined) throw new Error("no stream was opened");
  return source;
}

async function startTest() {
  await waitFor(() =>
    expect(document.querySelector("[data-node-key]")).not.toBeNull(),
  );
  await userEvent.click(screen.getByRole("button", { name: "Test workflow" }));
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  storeRef = null;
});

describe("Test workflow", () => {
  it("plays a branching Run on the canvas: statuses on the tiles, the fired branch lit and the skipped one dimmed", async () => {
    current = {
      run: run(),
      steps: [
        step({ id: "s1", node_key: "a", status: "succeeded", edge_states: {} }),
        step({
          id: "s2",
          node_key: "cond",
          status: "running",
          edge_states: { e1: "fired" },
        }),
      ],
    };
    const calls = stubApi();
    renderEditor();
    await startTest();

    // The Draft is saved first (nothing pending here), then the Test Run starts with the payload.
    const start = calls.find((call) => call.method === "POST");
    expect(start?.url).toContain("/workflows/wf1/test-runs");
    expect(start?.body).toEqual({ payload: {} });

    await waitFor(() => expect(tile("cond").dataset.status).toBe("running"));
    expect(tile("a").dataset.status).toBe("succeeded");
    expect(tile("yes").dataset.status).toBe("idle");
    const banner = await screen.findByRole("region", { name: "Run playback" });
    expect(
      within(banner).getByRole("status", { name: "Run status" }).textContent,
    ).toBe("running");
    expect(within(banner).getByRole("button", { name: "Cancel" })).toBeTruthy();

    // The condition takes its true branch; the false branch is skipped.
    current = {
      run: run({
        status: "succeeded",
        pending_steps: 0,
        finished_at: "2026-12-06T00:00:05Z",
      }),
      steps: [
        step({ id: "s1", node_key: "a", edge_states: {} }),
        step({
          id: "s2",
          node_key: "cond",
          emitted_port: "true",
          edge_states: { e1: "fired" },
        }),
        step({ id: "s3", node_key: "yes", edge_states: { e2: "fired" } }),
        step({
          id: "s4",
          node_key: "no",
          status: "skipped",
          edge_states: { e3: "skipped" },
        }),
        step({
          id: "s5",
          node_key: "handler",
          status: "skipped",
          edge_states: { e4: "skipped" },
        }),
      ],
    };
    act(() => {
      stream().open();
      stream().emit(
        "step_status",
        event(1, "step_status", { status: "succeeded" }, "s3", "yes"),
        1,
      );
      stream().emit(
        "run_status",
        event(2, "run_status", { status: "succeeded" }),
        2,
      );
    });

    await waitFor(() => expect(tile("yes").dataset.status).toBe("succeeded"));
    expect(tile("no").dataset.status).toBe("skipped");
    await waitFor(() => expect(edgeClasses("e2")).toContain("aw-edge--fired"));
    expect(edgeClasses("e1")).toContain("aw-edge--fired");
    expect(edgeClasses("e3")).toContain("aw-edge--skipped");
    expect(edgeClasses("e4")).toContain("aw-edge--skipped");
    expect(
      within(banner).getByRole("status", { name: "Run status" }).textContent,
    ).toBe("succeeded");
    // A finished Run has nothing to cancel.
    expect(within(banner).queryByRole("button", { name: "Cancel" })).toBeNull();
  });

  it("shows an error-edge Run: the failing Node failed, its error Edge fired and the handler ran", async () => {
    current = {
      run: run({
        status: "succeeded",
        pending_steps: 0,
        finished_at: "2026-12-06T00:00:05Z",
      }),
      steps: [
        step({
          id: "s1",
          node_key: "a",
          status: "failed",
          handled: true,
          error: { error_class: "http_5xx", message: "gateway down" },
        }),
        step({ id: "s2", node_key: "handler", edge_states: { e4: "fired" } }),
        step({
          id: "s3",
          node_key: "cond",
          status: "skipped",
          edge_states: { e1: "skipped" },
        }),
      ],
    };
    stubApi();
    renderEditor();
    await startTest();

    await waitFor(() => expect(tile("a").dataset.status).toBe("failed"));
    expect(within(tile("a")).getByLabelText("Failed")).toBeTruthy();
    expect(tile("handler").dataset.status).toBe("succeeded");
    await waitFor(() => expect(edgeClasses("e4")).toContain("aw-edge--fired"));
    expect(edgeClasses("e1")).toContain("aw-edge--skipped");
  });

  it("marks a Node waiting for an Approval and links to the approvals", async () => {
    current = {
      run: run(),
      steps: [
        step({ id: "s1", node_key: "a" }),
        step({
          id: "s2",
          node_key: "cond",
          status: "waiting",
          node_type: "approval",
        }),
      ],
    };
    stubApi();
    renderEditor();
    await startTest();

    await waitFor(() => expect(tile("cond").dataset.status).toBe("waiting"));
    expect(
      (
        await screen.findByRole("link", { name: "Review approvals" })
      ).getAttribute("href"),
    ).toBe("/approvals");
  });

  it("resumes after a reconnect from the last seq and does not duplicate events", async () => {
    current = {
      run: run(),
      steps: [step({ id: "s1", node_key: "a", status: "running" })],
    };
    stubApi();
    const client = renderEditor();
    await startTest();
    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(1));

    const first = stream();
    expect(first.url).toBe("/api/v1/runs/r1/stream?after=0");
    act(() => {
      first.open();
      first.emit(
        "step_status",
        event(1, "step_status", { status: "running" }, "s1", "a"),
        1,
      );
      first.emit("log", event(2, "log", { message: "hi" }, "s1", "a"), 2);
    });
    act(() => first.fail(FakeEventSource.CLOSED));

    await waitFor(() => expect(FakeEventSource.instances).toHaveLength(2), {
      timeout: 3000,
    });
    expect(FakeEventSource.instances[1].url).toBe(
      "/api/v1/runs/r1/stream?after=2",
    );

    act(() => {
      FakeEventSource.instances[1].open();
      // The server may repeat an event around the resume point; it is not recorded twice.
      FakeEventSource.instances[1].emit(
        "log",
        event(2, "log", { message: "hi" }, "s1", "a"),
        2,
      );
      FakeEventSource.instances[1].emit(
        "log",
        event(3, "log", { message: "again" }, "s1", "a"),
        3,
      );
    });
    const events = client.getQueryData<RunEvent[]>(runTimelineKey("r1")) ?? [];
    expect(events.map((item) => item.seq)).toEqual([1, 2, 3]);
  });

  it("cancels an active Run from the banner", async () => {
    current = {
      run: run(),
      steps: [step({ id: "s1", node_key: "a", status: "running" })],
    };
    const calls = stubApi({
      "POST /api/v1/runs/r1/cancel": () => {
        current = {
          run: run({
            status: "cancelled",
            pending_steps: 0,
            finished_at: "2026-12-06T00:00:02Z",
          }),
          steps: [step({ id: "s1", node_key: "a", status: "cancelled" })],
        };
        return jsonResponse(200, current.run);
      },
    });
    renderEditor();
    await startTest();

    const banner = await screen.findByRole("region", { name: "Run playback" });
    await userEvent.click(
      await within(banner).findByRole("button", { name: "Cancel" }),
    );

    await waitFor(() =>
      expect(
        within(banner).getByRole("status", { name: "Run status" }).textContent,
      ).toBe("cancelled"),
    );
    expect(calls.some((call) => call.url.endsWith("/runs/r1/cancel"))).toBe(
      true,
    );
    expect(tile("a").dataset.status).toBe("skipped");
  });

  it("highlights the Draft's problems when the server refuses the Test Run", async () => {
    const problems: ValidationIssue[] = [
      {
        node_key: "a",
        path: "/nodes/0/config",
        code: "bad_config",
        message: "Config is wrong",
      },
    ];
    stubApi({
      "POST /api/v1/workflows/wf1/test-runs": () =>
        problemResponse(422, "graph_invalid", "The workflow draft is invalid", {
          errors: problems,
        }),
    });
    renderEditor();
    await startTest();

    const list = await screen.findByRole("list", { name: "Problems" });
    expect(list.textContent).toContain("Config is wrong");
    expect(screen.queryByRole("region", { name: "Run playback" })).toBeNull();
  });

  it("does not start a Run when the payload is not a JSON object", async () => {
    const calls = stubApi();
    renderEditor();
    await waitFor(() =>
      expect(document.querySelector("[data-node-key]")).not.toBeNull(),
    );
    await userEvent.click(screen.getByRole("button", { name: "Test payload" }));
    const field = await screen.findByLabelText(/Test payload \(JSON/);
    await userEvent.clear(field);
    await userEvent.click(field);
    await userEvent.paste("[1, 2]");
    await userEvent.click(screen.getByRole("button", { name: /Run test/ }));

    expect(
      await screen.findByText("The payload must be a JSON object"),
    ).toBeTruthy();
    expect(calls.some((call) => call.method === "POST")).toBe(false);
  });

  it("sends the typed payload", async () => {
    current = { run: run(), steps: [] };
    const calls = stubApi();
    renderEditor();
    await waitFor(() =>
      expect(document.querySelector("[data-node-key]")).not.toBeNull(),
    );
    await userEvent.click(screen.getByRole("button", { name: "Test payload" }));
    const field = await screen.findByLabelText(/Test payload \(JSON/);
    await userEvent.clear(field);
    await userEvent.click(field);
    await userEvent.paste('{"order":7}');
    await userEvent.click(screen.getByRole("button", { name: /Run test/ }));

    await waitFor(() =>
      expect(calls.some((call) => call.method === "POST")).toBe(true),
    );
    expect(calls.find((call) => call.method === "POST")?.body).toEqual({
      payload: { order: 7 },
    });
  });
});

describe("leaving playback", () => {
  it("returns the canvas to editing when the banner is closed", async () => {
    current = {
      run: run(),
      steps: [step({ id: "s1", node_key: "a", status: "running" })],
    };
    stubApi();
    renderEditor();
    await startTest();
    await waitFor(() => expect(tile("a").dataset.status).toBe("running"));

    await userEvent.click(screen.getByRole("button", { name: "Close run" }));

    await waitFor(() => expect(tile("a").dataset.status).toBe("idle"));
    expect(screen.queryByRole("region", { name: "Run playback" })).toBeNull();
    expect(store().getState().overlay).toBeNull();
  });

  it("clears the Run view when the Draft is edited, and says so", async () => {
    current = {
      run: run(),
      steps: [step({ id: "s1", node_key: "a", status: "running" })],
    };
    stubApi({
      "PATCH /api/v1/workflows/wf1": () => jsonResponse(200, workflow()),
    });
    renderEditor();
    await startTest();
    await waitFor(() => expect(tile("a").dataset.status).toBe("running"));

    await userEvent.click(
      screen.getByRole("button", { name: "Add a step after yes" }),
    );
    await userEvent.click(
      await screen.findByRole("option", { name: /^Transform/ }),
    );

    expect(
      await screen.findByText(/Editing cleared the Run view/),
    ).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Run playback" })).toBeNull();
    expect(tile("a").dataset.status).toBe("idle");
  });

  it("does not open the panel when a Run starts, even with a Node already selected", async () => {
    current = { run: run(), steps: [step({ id: "s1", node_key: "a" })] };
    stubApi();
    renderEditor();
    act(() => store().selectNode("a"));

    await startTest();
    await waitFor(() => expect(tile("a").dataset.status).toBe("succeeded"));

    expect(store().getState().openedNodeKey).toBeNull();
  });

  it("opens the Step's data in the panel when a Node is clicked during playback", async () => {
    current = { run: run(), steps: [step({ id: "s1", node_key: "a" })] };
    stubApi();
    renderEditor();
    await startTest();
    await waitFor(() => expect(tile("a").dataset.status).toBe("succeeded"));

    act(() => store().selectNode("a"));

    expect(store().getState().openedNodeKey).toBe("a");
  });
});

describe("the Runs tab", () => {
  it("lists this Workflow's Runs and plays a past one back on the Version it was pinned to, labelled", async () => {
    const older: Draft = {
      schema_version: 1,
      nodes: [
        node("a", "transform", 0, 100),
        node("old", "transform", 250, 100),
      ],
      edges: [{ id: "o1", from: "a", port: "main", to: "old" }],
    };
    const past = run({
      id: "r9",
      workflow_version_id: "v2",
      trigger_kind: "webhook",
      status: "succeeded",
      pending_steps: 0,
      finished_at: "2026-12-06T00:00:03Z",
    });
    current = { run: past, steps: [] };
    stubApi({
      "GET /api/v1/workflows/wf1/runs": () =>
        jsonResponse(200, { items: [past], next_cursor: null }),
      "GET /api/v1/runs/r9": () => jsonResponse(200, past),
      "GET /api/v1/runs/r9/steps": () =>
        jsonResponse(200, {
          items: [
            step({ id: "p1", node_key: "a" }),
            step({ id: "p2", node_key: "old", edge_states: { o1: "fired" } }),
          ],
          next_cursor: null,
        }),
      "GET /api/v1/workflows/wf1/versions/v2": () =>
        jsonResponse(200, {
          id: "v2",
          version_no: 2,
          graph: older,
          is_active: false,
        }),
    });
    renderEditor();
    await waitFor(() =>
      expect(document.querySelector("[data-node-key]")).not.toBeNull(),
    );

    await userEvent.click(screen.getByRole("button", { name: "Runs" }));
    const list = await screen.findByRole("list", { name: "Workflow runs" });
    await userEvent.click(
      within(list).getByRole("button", { name: /webhook/ }),
    );

    await waitFor(() => expect(tile("old").dataset.status).toBe("succeeded"));
    // The canvas shows the Version's graph, not the Draft's.
    expect(document.querySelector('[data-node-key="cond"]')).toBeNull();
    const banner = screen.getByRole("region", { name: "Run playback" });
    expect(
      within(banner).getByText("Version 2, differs from the Draft"),
    ).toBeTruthy();
    expect(within(banner).getByText(/Read-only/)).toBeTruthy();
    await waitFor(() => expect(edgeClasses("o1")).toContain("aw-edge--fired"));
    // The Run had finished, so no stream was opened for it.
    expect(FakeEventSource.instances).toHaveLength(0);
    // The Draft is untouched.
    expect(store().getState().draft).toEqual(DRAFT);
  });
});

function Probe() {
  const steps = useLastRunSteps();
  const one = useLastRunStep("a");
  return (
    <output>
      {`${Object.keys(steps).join(",")}|${JSON.stringify(steps.a?.output ?? null)}|${one?.attempts.length ?? "none"}`}
    </output>
  );
}

describe("the last Run hooks", () => {
  function renderProbe() {
    render(
      <QueryClientProvider client={createQueryClient()}>
        <MemoryRouter>
          <EditorProvider workflow={workflow()} nodeTypes={CATALOG}>
            <Probe />
          </EditorProvider>
        </MemoryRouter>
      </QueryClientProvider>,
    );
  }

  it("return nothing when the Workflow has no Run", async () => {
    stubApi();
    renderProbe();
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toBe("|null|none"),
    );
  });

  it("return the newest Run's Steps, by Node key, and one Node's Attempts", async () => {
    const latest = run({ id: "r1", status: "succeeded", pending_steps: 0 });
    current = {
      run: latest,
      steps: [step({ id: "s1", node_key: "a", output: { said: "hi" } })],
    };
    stubApi({
      "GET /api/v1/workflows/wf1/runs": () =>
        jsonResponse(200, { items: [latest], next_cursor: null }),
      "GET /api/v1/runs/r1/steps/s1/attempts": () =>
        jsonResponse(200, {
          items: [
            {
              attempt_no: 1,
              started_at: null,
              finished_at: null,
              outcome: "succeeded",
              error_class: null,
              message: null,
            },
          ],
          next_cursor: null,
        }),
    });
    renderProbe();

    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toBe('a|{"said":"hi"}|1'),
    );
  });
});
