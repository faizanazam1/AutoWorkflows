import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";
import { createQueryClient } from "../api/queryClient";
import type { DeadLetterItem } from "../api/types";
import { routes } from "../routes";
import { jsonResponse, stubFetch } from "../test/fetchStub";

describe("the dead-letter queue", () => {
  it("lists unhandled failures with their workflow, step, error and a link to the run", async () => {
    const items: DeadLetterItem[] = [
      {
        step_id: "s1",
        run_id: "r9",
        workflow_id: "wf1",
        workflow_name: "Orders",
        node_key: "charge",
        node_type: "http.request",
        error: { error_class: "http_5xx", message: "gateway down" },
        attempt: 3,
        failed_at: "2026-12-06T09:00:02Z",
        run_created_at: "2026-12-06T09:00:00Z",
      },
    ];
    stubFetch({
      "GET /api/v1/dead-letter": () =>
        jsonResponse(200, { items, next_cursor: null }),
    });
    const router = createMemoryRouter(routes, {
      initialEntries: ["/failed-runs"],
    });
    render(
      <QueryClientProvider client={createQueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );

    const table = await screen.findByRole("table");
    const row = within(table).getAllByRole("row")[1];
    expect(within(row).getByText("Orders")).toBeTruthy();
    expect(within(row).getByText("charge")).toBeTruthy();
    expect(within(row).getByText("gateway down")).toBeTruthy();
    expect(
      within(row).getByRole("link", { name: "View run" }).getAttribute("href"),
    ).toBe("/runs/r9");
  });

  it("says when nothing is waiting", async () => {
    stubFetch({
      "GET /api/v1/dead-letter": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const router = createMemoryRouter(routes, {
      initialEntries: ["/failed-runs"],
    });
    render(
      <QueryClientProvider client={createQueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );

    expect(await screen.findByText("Nothing is waiting here.")).toBeTruthy();
  });

  it("replays from the failing Step and opens the new run", async () => {
    const items: DeadLetterItem[] = [
      {
        step_id: "s1",
        run_id: "r9",
        workflow_id: "wf1",
        workflow_name: "Orders",
        node_key: "charge",
        node_type: "http.request",
        error: { message: "gateway down" },
        attempt: 3,
        failed_at: "2026-12-06T09:00:00Z",
        run_created_at: "2026-12-06T08:59:00Z",
      },
    ];
    const calls = stubFetch({
      "GET /api/v1/dead-letter": () =>
        jsonResponse(200, { items, next_cursor: null }),
      "POST /api/v1/runs/r9/replay": () => jsonResponse(201, { id: "r10" }),
      "GET /api/v1/runs/r10": () =>
        jsonResponse(200, {
          id: "r10",
          status: "queued",
          workflow_id: "wf1",
          trigger_kind: "replay",
          created_at: "2026-12-06T09:01:00Z",
          started_at: null,
          finished_at: null,
        }),
      "GET /api/v1/runs/r10/steps": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const router = createMemoryRouter(routes, {
      initialEntries: ["/failed-runs"],
    });
    render(
      <QueryClientProvider client={createQueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );

    await userEvent.click(
      await screen.findByRole("button", { name: "Replay from charge" }),
    );

    await waitFor(() =>
      expect(router.state.location.pathname).toBe("/runs/r10"),
    );
    const replay = calls.find((call) => call.method === "POST");
    expect(replay?.body).toEqual({ from_node_key: "charge" });
  });
});
