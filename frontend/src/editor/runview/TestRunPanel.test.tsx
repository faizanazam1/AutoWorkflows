import { QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ValidationIssue } from "../../api/client";
import { createQueryClient } from "../../api/queryClient";
import type {
  Draft,
  NodeTypeInfo,
  Run,
  RunStep,
  Workflow,
} from "../../api/types";
import {
  type FetchCall,
  jsonResponse,
  problemResponse,
  stubFetch,
} from "../../test/fetchStub";
import { Editor } from "../Editor";
import { TestRunPanel } from "./TestRunPanel";

const DRAFT: Draft = {
  schema_version: 1,
  nodes: [
    {
      key: "a",
      type: "test.echo",
      type_version: 1,
      config: {},
      ui: { x: 0, y: 0 },
    },
  ],
  edges: [],
};

const CATALOG: NodeTypeInfo[] = [
  {
    type: "test.echo",
    type_version: 1,
    ports: ["main"],
    expression_fields: [],
    config_schema: {},
  },
];

function run(status: Run["status"]): Run {
  return {
    id: "r1",
    workflow_id: "wf1",
    workflow_version_id: "v-test",
    status,
    failure_reason: null,
    trigger_kind: "test",
    trigger_payload: { order: 7 },
    lineage_id: "lin-r1",
    replay_of_run_id: null,
    rerun_of_run_id: null,
    created_at: "2026-12-06T00:00:00Z",
    started_at: "2026-12-06T00:00:00Z",
    finished_at: status === "running" ? null : "2026-12-06T00:00:01Z",
    pending_steps: status === "running" ? 1 : 0,
  };
}

function step(key: string, status: string): RunStep {
  return {
    id: `s-${key}`,
    node_key: key,
    node_type: "test.echo",
    status,
    attempt: 1,
    input: null,
    output: status === "succeeded" ? { said: key } : null,
    error: null,
    emitted_port: null,
    handled: false,
    started_at: null,
    finished_at: null,
  };
}

/** Answers each read in order: the Run and Steps move from running to succeeded on the second read. */
function stubRun() {
  let reads = 0;
  return {
    run: () => {
      reads += 1;
      return jsonResponse(200, run(reads === 1 ? "running" : "succeeded"));
    },
    steps: () => {
      const done = reads >= 2;
      return jsonResponse(200, {
        items: [
          step("a", "succeeded"),
          step("b", done ? "succeeded" : "running"),
        ],
        next_cursor: null,
      });
    },
  };
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("TestRunPanel", () => {
  it("saves the Draft first, starts a Test Run with the payload, and shows its steps as they finish", async () => {
    const order: string[] = [];
    const flush = vi.fn(async () => {
      order.push("flush");
    });
    const reads = stubRun();
    const calls = stubFetch({
      "POST /api/v1/workflows/wf1/test-runs": () => {
        order.push("start");
        return jsonResponse(201, run("running"));
      },
      "GET /api/v1/runs/r1": reads.run,
      "GET /api/v1/runs/r1/steps": reads.steps,
    });

    render(
      <QueryClientProvider client={createQueryClient()}>
        <MemoryRouter>
          <TestRunPanel
            workflowId="wf1"
            flush={flush}
            onProblems={() => undefined}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    fireEvent.change(screen.getByLabelText(/Test payload/), {
      target: { value: '{"order":7}' },
    });
    await userEvent.click(screen.getByRole("button", { name: "Test run" }));

    await screen.findByText(/^Test run running/, undefined, { timeout: 3000 });
    expect(order).toEqual(["flush", "start"]);
    const start = calls.find(
      (call: FetchCall) => call.method === "POST",
    ) as FetchCall;
    expect(start.body).toEqual({ payload: { order: 7 } });

    // The second read finishes the Run, and polling stops there.
    await screen.findByText(/^Test run succeeded/, undefined, {
      timeout: 4000,
    });
    const steps = screen.getByRole("list", { name: "Test run steps" });
    expect(steps.textContent).toContain("a");
    expect(steps.textContent).toContain("succeeded");
    expect(steps.textContent).not.toContain("running");

    // The run's own page has the live timeline.
    expect(
      screen.getByRole("link", { name: "Open run" }).getAttribute("href"),
    ).toBe("/runs/r1");
  });

  it("shows the Draft's problems when the server refuses the test run", async () => {
    const problems: ValidationIssue[] = [
      {
        node_key: "a",
        path: "/nodes/0/type",
        code: "unknown_type",
        message: "Unknown node type",
      },
    ];
    stubFetch({
      "POST /api/v1/workflows/wf1/test-runs": () =>
        problemResponse(422, "graph_invalid", "The workflow draft is invalid", {
          errors: problems,
        }),
    });
    const onProblems = vi.fn();

    render(
      <QueryClientProvider client={createQueryClient()}>
        <MemoryRouter>
          <TestRunPanel
            workflowId="wf1"
            flush={async () => undefined}
            onProblems={onProblems}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await userEvent.click(screen.getByRole("button", { name: "Test run" }));

    await waitFor(() => expect(onProblems).toHaveBeenCalledWith(problems));
    expect(
      await screen.findByText("The workflow draft is invalid"),
    ).toBeDefined();
  });

  it("does not start a run when the payload is not a JSON object", async () => {
    const calls = stubFetch({});

    render(
      <QueryClientProvider client={createQueryClient()}>
        <MemoryRouter>
          <TestRunPanel
            workflowId="wf1"
            flush={async () => undefined}
            onProblems={() => undefined}
          />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    fireEvent.change(screen.getByLabelText(/Test payload/), {
      target: { value: "[1, 2]" },
    });
    await userEvent.click(screen.getByRole("button", { name: "Test run" }));

    expect(
      await screen.findByText("The payload must be a JSON object"),
    ).toBeDefined();
    expect(calls.some((call) => call.method === "POST")).toBe(false);
  });
});

describe("editor test run", () => {
  it("highlights the Draft's problems in the editor when a test run is refused", async () => {
    const workflow: Workflow = {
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
    stubFetch({
      "POST /api/v1/workflows/wf1/test-runs": () =>
        problemResponse(422, "graph_invalid", "The workflow draft is invalid", {
          errors: [
            {
              node_key: "a",
              path: "/nodes/0/config",
              code: "bad_config",
              message: "Config is wrong",
            },
          ],
        }),
    });

    render(
      <QueryClientProvider client={createQueryClient()}>
        <MemoryRouter>
          <Editor workflow={workflow} nodeTypes={CATALOG} />
        </MemoryRouter>
      </QueryClientProvider>,
    );

    await userEvent.click(screen.getByRole("button", { name: "Test run" }));

    const problems = await screen.findByRole("list", { name: "Problems" });
    expect(problems.textContent).toContain("Config is wrong");
    expect(
      screen.getByRole("button", { name: "a" }).closest("li"),
    ).not.toBeNull();
  });
});
