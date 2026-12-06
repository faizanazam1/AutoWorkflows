import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";
import { createQueryClient } from "../api/queryClient";
import type { Account, DeadLetterItem } from "../api/types";
import { routes } from "../routes";
import { jsonResponse, stubFetch } from "../test/fetchStub";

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
      "GET /api/v1/auth/me": () => jsonResponse(200, ACCOUNT),
      "GET /api/v1/dead-letter": () =>
        jsonResponse(200, { items, next_cursor: null }),
    });
    const router = createMemoryRouter(routes, {
      initialEntries: ["/dead-letter"],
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
      "GET /api/v1/auth/me": () => jsonResponse(200, ACCOUNT),
      "GET /api/v1/dead-letter": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const router = createMemoryRouter(routes, {
      initialEntries: ["/dead-letter"],
    });
    render(
      <QueryClientProvider client={createQueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    );

    expect(
      await screen.findByText("Nothing is waiting in the dead-letter queue."),
    ).toBeTruthy();
  });
});
