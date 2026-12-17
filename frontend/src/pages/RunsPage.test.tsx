import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";
import { createQueryClient } from "../api/queryClient";
import type { RunListRow as RunListItem } from "../api/runs";
import { routes } from "../routes";
import { jsonResponse, stubFetch } from "../test/fetchStub";

function item(
  id: string,
  workflowName: string,
  overrides: Partial<RunListItem> = {},
): RunListItem {
  return {
    id,
    workflow_id: `wf-${workflowName}`,
    workflow_name: workflowName,
    workflow_version_id: "v1",
    status: "succeeded",
    failure_reason: null,
    trigger_kind: "manual",
    trigger_payload: {},
    lineage_id: `lin-${id}`,
    replay_of_run_id: null,
    rerun_of_run_id: null,
    created_at: "2026-12-06T09:00:00Z",
    started_at: "2026-12-06T09:00:00Z",
    finished_at: "2026-12-06T09:00:02Z",
    pending_steps: 0,
    ...overrides,
  };
}

function renderRuns() {
  const router = createMemoryRouter(routes, { initialEntries: ["/runs"] });
  render(
    <QueryClientProvider client={createQueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

describe("the Run history", () => {
  it("lists runs with their workflow, status, trigger, start and duration, then loads the next page", async () => {
    const calls = stubFetch({
      "GET /api/v1/workflows": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
      "GET /api/v1/runs": (call) => {
        const cursor = new URL(call.url, "http://localhost").searchParams.get(
          "cursor",
        );
        return cursor === null
          ? jsonResponse(200, {
              items: [
                item("r3", "Orders", {
                  status: "failed",
                  trigger_kind: "cron",
                }),
                item("r2", "Mail"),
              ],
              next_cursor: "r2",
            })
          : jsonResponse(200, {
              items: [item("r1", "Orders", { finished_at: null })],
              next_cursor: null,
            });
      },
    });
    renderRuns();

    const table = await screen.findByRole("table");
    const firstRow = within(table).getAllByRole("row")[1];
    expect(within(firstRow).getByText("Orders")).toBeTruthy();
    expect(within(firstRow).getByText("failed")).toBeTruthy();
    expect(within(firstRow).getByText("cron")).toBeTruthy();
    expect(within(firstRow).getByText("2.0 s")).toBeTruthy();
    expect(
      within(firstRow)
        .getByRole("link", { name: "Open run of Orders" })
        .getAttribute("href"),
    ).toBe("/runs/r3");

    await userEvent.click(screen.getByRole("button", { name: "Load more" }));

    expect(await screen.findByText("In progress")).toBeTruthy();
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    const cursorCall = calls.find((call) => call.url.includes("cursor=r2"));
    expect(cursorCall).toBeDefined();
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("passes the status and workflow filters to the API", async () => {
    const calls = stubFetch({
      "GET /api/v1/workflows": () =>
        jsonResponse(200, {
          items: [{ id: "wf-orders", name: "Orders" }],
          next_cursor: null,
        }),
      "GET /api/v1/runs": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    renderRuns();
    await screen.findByText("No runs match these filters.");

    await userEvent.selectOptions(screen.getByLabelText("Status"), "failed");
    await userEvent.selectOptions(
      screen.getByLabelText("Workflow"),
      "wf-orders",
    );

    const last = calls
      .filter((call) => call.url.includes("/api/v1/runs?"))
      .at(-1);
    expect(last?.url).toContain("status=failed");
    expect(last?.url).toContain("workflow_id=wf-orders");
  });

  it("narrows by trigger kind and time on the pages read, and links the child runs of one parent", async () => {
    const recent = new Date(Date.now() - 600_000).toISOString();
    stubFetch({
      "GET /api/v1/workflows": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
      "GET /api/v1/runs": () =>
        jsonResponse(200, {
          items: [
            item("r1", "Orders", {
              trigger_kind: "webhook",
              created_at: recent,
            }),
            item("r2", "Orders", { trigger_kind: "cron", created_at: recent }),
            item("r3", "Orders", {
              trigger_kind: "webhook",
              created_at: "2020-01-01T00:00:00Z",
            }),
          ],
          next_cursor: null,
        }),
    });
    renderRuns();
    await screen.findAllByRole("link", { name: /Open run of Orders/ });
    expect(
      screen.getAllByRole("link", { name: /Open run of Orders/ }),
    ).toHaveLength(3);

    await userEvent.selectOptions(screen.getByLabelText("Trigger"), "webhook");
    expect(
      screen.getAllByRole("link", { name: /Open run of Orders/ }),
    ).toHaveLength(2);

    await userEvent.selectOptions(screen.getByLabelText("Time"), "24h");
    expect(
      screen.getAllByRole("link", { name: /Open run of Orders/ }),
    ).toHaveLength(1);
  });

  it("shows only the child runs of the parent named in the address", async () => {
    stubFetch({
      "GET /api/v1/workflows": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
      "GET /api/v1/runs": () =>
        jsonResponse(200, {
          items: [
            item("c1", "Body", { trigger_kind: "child", parent_run_id: "p1" }),
            item("c2", "Body", { trigger_kind: "child", parent_run_id: "p2" }),
          ],
          next_cursor: null,
        }),
    });
    const router = createMemoryRouter(routes, {
      initialEntries: ["/runs?parent=p1"],
    });
    render(
      <QueryClientProvider client={createQueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );
    const links = await screen.findAllByRole("link", {
      name: /Open run of Body/,
    });
    expect(links).toHaveLength(1);
    expect(links[0].getAttribute("href")).toBe("/runs/c1");
  });
});
