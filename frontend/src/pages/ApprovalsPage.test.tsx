import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";
import { createQueryClient } from "../api/queryClient";
import type { Account, ApprovalItem } from "../api/types";
import { routes } from "../routes";
import {
  type FetchCall,
  jsonResponse,
  problemResponse,
  stubFetch,
} from "../test/fetchStub";

function account(role: Account["role"]): Account {
  return {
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
    role,
  };
}

const PENDING: ApprovalItem = {
  id: "a1",
  run_id: "r9",
  step_id: "s1",
  node_key: "gate",
  workflow_id: "wf1",
  workflow_name: "Releases",
  message: "Ship release 7?",
  status: "pending",
  comment: null,
  decided_by: null,
  decided_at: null,
  created_at: "2026-12-06T09:00:00Z",
};

function renderPage() {
  const router = createMemoryRouter(routes, {
    initialEntries: ["/approvals"],
  });
  render(
    <QueryClientProvider client={createQueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
}

function bodyOf(call: FetchCall): unknown {
  return call.body;
}

describe("the approvals page", () => {
  it("lists pending approvals with their workflow, message and a link to the run", async () => {
    stubFetch({
      "GET /api/v1/auth/me": () => jsonResponse(200, account("owner")),
      "GET /api/v1/approvals": () =>
        jsonResponse(200, { items: [PENDING], next_cursor: null }),
    });
    renderPage();

    const table = await screen.findByRole("table");
    const row = within(table).getAllByRole("row")[1];
    expect(within(row).getByText("Releases")).toBeTruthy();
    expect(within(row).getByText("gate")).toBeTruthy();
    expect(within(row).getByText("Ship release 7?")).toBeTruthy();
    expect(
      within(row).getByRole("link", { name: "View run" }).getAttribute("href"),
    ).toBe("/runs/r9");
  });

  it("gives an editor the approve and reject buttons", async () => {
    stubFetch({
      "GET /api/v1/auth/me": () => jsonResponse(200, account("editor")),
      "GET /api/v1/approvals": () =>
        jsonResponse(200, { items: [PENDING], next_cursor: null }),
    });
    renderPage();

    const table = await screen.findByRole("table");
    const row = within(table).getAllByRole("row")[1];
    expect(within(row).getByRole("button", { name: "Approve" })).toBeTruthy();
    expect(within(row).getByRole("button", { name: "Reject" })).toBeTruthy();
  });

  it("shows a viewer the list but no decision buttons", async () => {
    stubFetch({
      "GET /api/v1/auth/me": () => jsonResponse(200, account("viewer")),
      "GET /api/v1/approvals": () =>
        jsonResponse(200, { items: [PENDING], next_cursor: null }),
    });
    renderPage();

    const table = await screen.findByRole("table");
    expect(within(table).getByText("Ship release 7?")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Reject" })).toBeNull();
  });

  it("approves without a comment, then drops the approval from the refreshed list", async () => {
    let pending = [PENDING];
    const calls = stubFetch({
      "GET /api/v1/auth/me": () => jsonResponse(200, account("owner")),
      "GET /api/v1/approvals": () =>
        jsonResponse(200, { items: pending, next_cursor: null }),
      "POST /api/v1/approvals/a1/decision": () => {
        pending = [];
        return jsonResponse(200, {
          decision: "approved",
          comment: null,
          decided_by: "u1",
          decided_at: "2026-12-06T09:05:00Z",
        });
      },
    });
    renderPage();

    const user = userEvent.setup();
    const table = await screen.findByRole("table");
    const row = within(table).getAllByRole("row")[1];
    await user.click(within(row).getByRole("button", { name: "Approve" }));

    expect(
      await screen.findByText("No approvals are waiting for a decision."),
    ).toBeTruthy();
    const post = calls.find((call) => call.method === "POST");
    expect(bodyOf(post as FetchCall)).toEqual({
      decision: "approve",
      comment: null,
    });
    expect(post?.headers.get("X-Requested-With")).toBe("fetch");
  });

  it("sends a typed comment with a rejection", async () => {
    const calls = stubFetch({
      "GET /api/v1/auth/me": () => jsonResponse(200, account("editor")),
      "GET /api/v1/approvals": () =>
        jsonResponse(200, { items: [PENDING], next_cursor: null }),
      "POST /api/v1/approvals/a1/decision": () =>
        jsonResponse(200, {
          decision: "rejected",
          comment: "too risky",
          decided_by: "u1",
          decided_at: "2026-12-06T09:05:00Z",
        }),
    });
    renderPage();

    const user = userEvent.setup();
    const table = await screen.findByRole("table");
    const row = within(table).getAllByRole("row")[1];
    await user.type(within(row).getByRole("textbox"), "  too risky  ");
    await user.click(within(row).getByRole("button", { name: "Reject" }));

    await waitFor(() =>
      expect(calls.some((call) => call.method === "POST")).toBe(true),
    );
    const post = calls.find((call) => call.method === "POST");
    expect(bodyOf(post as FetchCall)).toEqual({
      decision: "reject",
      comment: "too risky",
    });
  });

  it("shows why a decision was refused, when another decision won first", async () => {
    stubFetch({
      "GET /api/v1/auth/me": () => jsonResponse(200, account("owner")),
      "GET /api/v1/approvals": () =>
        jsonResponse(200, { items: [PENDING], next_cursor: null }),
      "POST /api/v1/approvals/a1/decision": () =>
        problemResponse(
          409,
          "approval_decided",
          "The approval cannot be decided",
          { detail: "This approval has already been decided or timed out" },
        ),
    });
    renderPage();

    const user = userEvent.setup();
    const table = await screen.findByRole("table");
    const row = within(table).getAllByRole("row")[1];
    await user.click(within(row).getByRole("button", { name: "Approve" }));

    expect(await within(row).findByRole("alert")).toBeTruthy();
    expect(within(row).getByRole("alert").textContent).toContain(
      "already been decided or timed out",
    );
  });

  it("says when nothing is waiting", async () => {
    stubFetch({
      "GET /api/v1/auth/me": () => jsonResponse(200, account("viewer")),
      "GET /api/v1/approvals": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    renderPage();

    expect(
      await screen.findByText("No approvals are waiting for a decision."),
    ).toBeTruthy();
  });
});
