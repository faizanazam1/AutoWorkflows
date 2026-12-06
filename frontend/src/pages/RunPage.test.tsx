import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../api/queryClient";
import type { Account, Run, RunStep } from "../api/types";
import { routes } from "../routes";
import { FakeEventSource } from "../test/eventSource";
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

function run(overrides: Partial<Run> = {}): Run {
  return {
    id: "r1",
    workflow_id: "wf1",
    workflow_version_id: "v1",
    status: "running",
    failure_reason: null,
    trigger_kind: "manual",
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
  overrides: Partial<RunStep> & Pick<RunStep, "id" | "node_key">,
): RunStep {
  return {
    node_type: "test.echo",
    status: "succeeded",
    attempt: 1,
    input: null,
    output: null,
    error: null,
    emitted_port: null,
    handled: false,
    started_at: null,
    finished_at: null,
    ...overrides,
  };
}

/** What the stubbed API answers with now. Tests change it to show what a later re-read sees. */
let current: { run: Run; steps: RunStep[] };

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <QueryClientProvider client={createQueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

function stubRun(
  extra: Record<string, (call: FetchCall) => Response | Promise<Response>> = {},
) {
  return stubFetch({
    "GET /api/v1/auth/me": () => jsonResponse(200, ACCOUNT),
    "GET /api/v1/runs/r1": () => jsonResponse(200, current.run),
    "GET /api/v1/runs/r1/steps": () =>
      jsonResponse(200, { items: current.steps, next_cursor: null }),
    ...extra,
  });
}

function stepItem(name: string): HTMLElement {
  const list = screen.getByRole("list", { name: "Steps" });
  const heading = within(list).getByRole("heading", {
    name: new RegExp(`^${name}\\b`),
  });
  const item = heading.closest("li");
  if (item === null) throw new Error(`no Step item for ${name}`);
  return item;
}

function stream(): FakeEventSource {
  const source = FakeEventSource.instances.at(-1);
  if (source === undefined) throw new Error("no stream was opened");
  return source;
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("the Run view: steps and attempts", () => {
  it("shows each Step's input, output and error, and reads its Attempts only when opened", async () => {
    current = {
      run: run({
        status: "failed",
        pending_steps: 0,
        finished_at: "2026-12-06T00:00:05Z",
      }),
      steps: [
        step({
          id: "s1",
          node_key: "fetch",
          output: { ok: true },
          input: { url: "https://x.test" },
        }),
        step({
          id: "s2",
          node_key: "charge",
          status: "failed",
          attempt: 2,
          error: { error_class: "http_5xx", message: "gateway down" },
        }),
      ],
    };
    const calls = stubRun({
      "GET /api/v1/runs/r1/steps/s2/attempts": () =>
        jsonResponse(200, {
          items: [
            {
              attempt_no: 1,
              started_at: null,
              finished_at: null,
              outcome: "retry_scheduled",
              error_class: "http_5xx",
              message: "503",
            },
            {
              attempt_no: 2,
              started_at: null,
              finished_at: null,
              outcome: "failed",
              error_class: "http_5xx",
              message: "gateway down",
            },
          ],
          next_cursor: null,
        }),
    });
    renderAt("/runs/r1");

    const fetchItem = await screen.findByRole("heading", { name: /^fetch/ });
    expect(fetchItem).toBeTruthy();
    const fetchStep = stepItem("fetch");
    expect(
      within(fetchStep).getByText(/"url": "https:\/\/x\.test"/),
    ).toBeTruthy();
    expect(within(fetchStep).getByText(/"ok": true/)).toBeTruthy();

    const charge = stepItem("charge");
    expect(within(charge).getByRole("alert").textContent).toContain(
      "gateway down",
    );
    expect(calls.some((call) => call.url.includes("/attempts"))).toBe(false);

    await userEvent.click(
      within(charge).getByRole("button", { name: "Show attempts" }),
    );

    const attempts = await within(charge).findByRole("list", {
      name: "Attempts",
    });
    expect(
      within(attempts).getByText(/Attempt 1: retry_scheduled/),
    ).toBeTruthy();
    expect(within(attempts).getByText(/Attempt 2: failed/)).toBeTruthy();
    expect(within(attempts).getAllByText(/http_5xx/)).toHaveLength(2);
    expect(calls.filter((call) => call.url.includes("/attempts"))).toHaveLength(
      1,
    );
  });
});

describe("the Run view: live timeline", () => {
  it("updates Step and Run statuses from SSE events and closes the stream at end", async () => {
    current = {
      run: run(),
      steps: [step({ id: "s1", node_key: "fetch", status: "running" })],
    };
    stubRun();
    renderAt("/runs/r1");

    await screen.findByRole("heading", { name: /^fetch/ });
    expect(stepItem("fetch").textContent).toContain("running");
    const source = stream();
    expect(source.url).toBe("/api/v1/runs/r1/stream?after=0");

    current = {
      run: run({
        status: "succeeded",
        pending_steps: 0,
        finished_at: "2026-12-06T00:00:05Z",
      }),
      steps: [
        step({
          id: "s1",
          node_key: "fetch",
          status: "succeeded",
          output: { done: 1 },
        }),
      ],
    };
    act(() => {
      source.open();
      source.emit(
        "step_status",
        event(1, "step_status", { status: "succeeded" }, "s1", "fetch"),
        1,
      );
      source.emit(
        "run_status",
        event(2, "run_status", { status: "succeeded" }),
        2,
      );
    });

    expect(await screen.findByText(/Run succeeded/)).toBeTruthy();
    expect(stepItem("fetch").textContent).toContain("succeeded");
    expect(
      within(screen.getByRole("list", { name: "Timeline" })).getAllByRole(
        "listitem",
      ),
    ).toHaveLength(2);

    act(() => source.emit("end", { status: "succeeded" }));
    expect(await screen.findByText("Finished")).toBeTruthy();
    expect(source.readyState).toBe(FakeEventSource.CLOSED);
  });
});

describe("the Run view: reconnect", () => {
  it("resumes from the last seq it received when the browser gives up", async () => {
    current = {
      run: run(),
      steps: [step({ id: "s1", node_key: "fetch", status: "running" })],
    };
    stubRun();
    renderAt("/runs/r1");
    await screen.findByRole("heading", { name: /^fetch/ });

    const first = stream();
    act(() => {
      first.open();
      first.emit(
        "log",
        event(1, "log", { message: "hello" }, "s1", "fetch"),
        1,
      );
      first.emit(
        "step_status",
        event(2, "step_status", { status: "running" }, "s1", "fetch"),
        2,
      );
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
      FakeEventSource.instances[1].emit(
        "run_status",
        event(3, "run_status", { status: "succeeded" }),
        3,
      );
    });
    expect(await screen.findByText(/Run succeeded/)).toBeTruthy();
  });

  it("leaves retries to the browser while it is still connecting", async () => {
    current = { run: run(), steps: [] };
    stubRun();
    renderAt("/runs/r1");
    await screen.findByText("No steps yet.");

    act(() => stream().fail(FakeEventSource.CONNECTING));

    expect(await screen.findByText("Reconnecting…")).toBeTruthy();
    expect(FakeEventSource.instances).toHaveLength(1);
  });
});

describe("the Run view: actions", () => {
  it("cancels a running Run after confirmation and shows it cancelled", async () => {
    current = { run: run(), steps: [] };
    const calls = stubRun({
      "POST /api/v1/runs/r1/cancel": () => {
        current = {
          ...current,
          run: run({
            status: "cancelled",
            pending_steps: 0,
            finished_at: "2026-12-06T00:00:09Z",
          }),
        };
        return jsonResponse(200, current.run);
      },
    });
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    renderAt("/runs/r1");

    await userEvent.click(
      await screen.findByRole("button", { name: "Cancel run" }),
    );

    expect(confirm).toHaveBeenCalled();
    await waitFor(() =>
      expect(
        screen.getByRole("heading", { name: /Run/ }).textContent,
      ).toContain("cancelled"),
    );
    expect(
      calls.some(
        (call) =>
          call.method === "POST" && call.url.endsWith("/api/v1/runs/r1/cancel"),
      ),
    ).toBe(true);
    expect(screen.queryByRole("button", { name: "Cancel run" })).toBeNull();
  });

  it("does not cancel when the confirmation is declined", async () => {
    current = { run: run(), steps: [] };
    const calls = stubRun();
    vi.spyOn(window, "confirm").mockReturnValue(false);
    renderAt("/runs/r1");

    await userEvent.click(
      await screen.findByRole("button", { name: "Cancel run" }),
    );

    expect(calls.some((call) => call.method === "POST")).toBe(false);
  });

  it("replays a failed Run from the chosen Step and opens the new Run", async () => {
    current = {
      run: run({
        status: "failed",
        pending_steps: 0,
        finished_at: "2026-12-06T00:00:05Z",
        failure_reason: "boom",
      }),
      steps: [
        step({ id: "s1", node_key: "fetch" }),
        step({ id: "s2", node_key: "charge", status: "failed" }),
      ],
    };
    const replayed = run({
      id: "r2",
      status: "queued",
      trigger_kind: "replay",
      replay_of_run_id: "r1",
    });
    const calls = stubRun({
      "POST /api/v1/runs/r1/replay": () => jsonResponse(201, replayed),
      "GET /api/v1/runs/r2": () => jsonResponse(200, replayed),
      "GET /api/v1/runs/r2/steps": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const router = renderAt("/runs/r1");

    await userEvent.selectOptions(
      await screen.findByLabelText("Replay from"),
      "charge",
    );
    await userEvent.click(screen.getByRole("button", { name: "Replay run" }));

    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/runs/r2"),
    );
    const replay = calls.find((call) =>
      call.url.endsWith("/api/v1/runs/r1/replay"),
    );
    expect(replay?.method).toBe("POST");
    expect(replay?.body).toEqual({ from_node_key: "charge" });
  });

  it("re-runs a finished Run and opens the new Run", async () => {
    current = {
      run: run({
        status: "succeeded",
        pending_steps: 0,
        finished_at: "2026-12-06T00:00:05Z",
      }),
      steps: [],
    };
    const rerun = run({
      id: "r3",
      status: "queued",
      trigger_kind: "rerun",
      rerun_of_run_id: "r1",
    });
    const calls = stubRun({
      "POST /api/v1/runs/r1/rerun": () => jsonResponse(201, rerun),
      "GET /api/v1/runs/r3": () => jsonResponse(200, rerun),
      "GET /api/v1/runs/r3/steps": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const router = renderAt("/runs/r1");

    await userEvent.click(
      await screen.findByRole("button", { name: "Re-run" }),
    );

    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/runs/r3"),
    );
    expect(
      calls.some(
        (call) =>
          call.method === "POST" && call.url.endsWith("/api/v1/runs/r1/rerun"),
      ),
    ).toBe(true);
  });

  it("shows the server's refusal when an action fails", async () => {
    current = {
      run: run({
        status: "succeeded",
        pending_steps: 0,
        finished_at: "2026-12-06T00:00:05Z",
      }),
      steps: [],
    };
    stubRun({
      "POST /api/v1/runs/r1/rerun": () =>
        problemResponse(409, "run_not_finished", "The run has not finished"),
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderAt("/runs/r1");

    await userEvent.click(
      await screen.findByRole("button", { name: "Re-run" }),
    );

    expect((await screen.findByRole("alert")).textContent).toContain(
      "The run has not finished",
    );
  });
});

/** A frame's data as the server sends it: the seq, kind and payload of one run_events row. */
function event(
  seq: number,
  kind: "run_status" | "step_status" | "log",
  data: Record<string, unknown>,
  stepId: string | null = null,
  nodeKey: string | null = null,
) {
  return {
    seq,
    kind,
    step_id: stepId,
    node_key: nodeKey,
    attempt: stepId === null ? null : 1,
    data,
    created_at: "2026-12-06T00:00:01Z",
  };
}

describe("the Run view: approvals", () => {
  it("links a waiting approval Step to the approvals page, and no other waiting Step", async () => {
    current = {
      run: run(),
      steps: [
        step({
          id: "s1",
          node_key: "gate",
          node_type: "approval",
          status: "waiting",
        }),
        step({
          id: "s2",
          node_key: "pause",
          node_type: "delay",
          status: "waiting",
        }),
      ],
    };
    stubRun();
    renderAt("/runs/r1");
    await screen.findByRole("list", { name: "Steps" });

    const gate = stepItem("gate");
    expect(
      within(gate)
        .getByRole("link", { name: "Review the pending approval" })
        .getAttribute("href"),
    ).toBe("/approvals");
    expect(
      within(stepItem("pause")).queryByRole("link", {
        name: "Review the pending approval",
      }),
    ).toBeNull();
  });
});
