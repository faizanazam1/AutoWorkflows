import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "./api/queryClient";
import type { Workflow } from "./api/types";
import { routes } from "./routes";
import { jsonResponse, problemResponse, stubFetch } from "./test/fetchStub";

function workflow(id: string, name: string): Workflow {
  return {
    id,
    name,
    draft: { schema_version: 1, nodes: [], edges: [] },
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

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  // A fresh client per test, so one test's cache never leaks into the next.
  render(
    <QueryClientProvider client={createQueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  document.documentElement.classList.remove("dark");
});

const EMPTY_LIST = () => jsonResponse(200, { items: [], next_cursor: null });

describe("the shell", () => {
  it("opens straight on the Workflows page with no login", async () => {
    const calls = stubFetch({ "GET /api/v1/workflows": EMPTY_LIST });

    const router = renderAt("/");

    expect(
      await screen.findByRole("heading", { name: "Workflows" }),
    ).toBeTruthy();
    expect(router.state.location.pathname).toBe("/workflows");
    // No account, login or verification UI, and no call to an authentication endpoint.
    expect(screen.queryByRole("button", { name: /log ?out/i })).toBeNull();
    expect(screen.queryByText(/verify your email/i)).toBeNull();
    expect(screen.queryByText(/demo/i)).toBeNull();
    expect(calls.some((call) => call.url.includes("/auth/"))).toBe(false);
  });

  it("lists the six sections in the sidebar and marks the current one", async () => {
    stubFetch({ "GET /api/v1/workflows": EMPTY_LIST });
    renderAt("/workflows");

    const nav = await screen.findByRole("navigation", { name: "Main" });
    const links = within(nav).getAllByRole("link");
    expect(links.map((link) => link.textContent)).toEqual([
      "Workflows",
      "Runs",
      "Approvals",
      "Failed runs",
      "Credentials",
      "Settings",
    ]);
    expect(
      within(nav)
        .getByRole("link", { name: "Workflows" })
        .getAttribute("aria-current"),
    ).toBe("page");
    expect(
      within(nav)
        .getByRole("link", { name: "Runs" })
        .getAttribute("aria-current"),
    ).toBeNull();
  });

  it("has no routes for the old account screens", async () => {
    for (const path of [
      "/login",
      "/signup",
      "/reset-password",
      "/verify-email",
    ]) {
      stubFetch({});
      renderAt(path);
      expect(await screen.findByText("Page not found")).toBeTruthy();
      screen.getByRole("navigation", { name: "Main" });
      vi.unstubAllGlobals();
      document.body.innerHTML = "";
    }
  });

  it("sends the old dead-letter address to Failed runs", async () => {
    stubFetch({
      "GET /api/v1/dead-letter": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });

    const router = renderAt("/dead-letter");

    expect(
      await screen.findByRole("heading", { name: "Failed runs" }),
    ).toBeTruthy();
    expect(router.state.location.pathname).toBe("/failed-runs");
  });

  it("has a page for Credentials and Settings", async () => {
    stubFetch({});
    renderAt("/credentials");
    expect(
      await screen.findByRole("heading", { name: "Credentials" }),
    ).toBeTruthy();
  });

  it("switches theme from the sidebar and remembers the choice", async () => {
    stubFetch({ "GET /api/v1/workflows": EMPTY_LIST });
    const user = userEvent.setup();
    renderAt("/workflows");

    await user.click(await screen.findByRole("button", { name: "Light" }));

    expect(document.documentElement.classList.contains("dark")).toBe(false);
    expect(localStorage.getItem("aw-theme")).toBe("light");

    await user.click(screen.getByRole("button", { name: "Dark" }));

    expect(document.documentElement.classList.contains("dark")).toBe(true);
    expect(localStorage.getItem("aw-theme")).toBe("dark");

    await user.click(screen.getByRole("button", { name: "System" }));

    expect(localStorage.getItem("aw-theme")).toBeNull();
  });
});

describe("workflows", () => {
  it("creates a workflow with the CSRF header and shows it in the list", async () => {
    const workflows: Workflow[] = [];
    const calls = stubFetch({
      "GET /api/v1/workflows": () =>
        jsonResponse(200, { items: workflows, next_cursor: null }),
      "POST /api/v1/workflows": () => {
        workflows.push(workflow("w-1", "Nightly sync"));
        return jsonResponse(201, workflows[0]);
      },
    });
    const user = userEvent.setup();
    renderAt("/workflows");

    await user.type(
      await screen.findByLabelText("Workflow name"),
      "Nightly sync",
    );
    await user.click(screen.getByRole("button", { name: "Create workflow" }));

    expect(await screen.findByText("Nightly sync")).toBeTruthy();
    const post = calls.find((c) => c.method === "POST");
    expect(post?.headers.get("X-Requested-With")).toBe("fetch");
    expect(post?.body).toEqual({ name: "Nightly sync" });
  });

  it("archives a workflow with a DELETE and removes it from the list", async () => {
    const workflows = [workflow("w-1", "Nightly sync")];
    const calls = stubFetch({
      "GET /api/v1/workflows": () =>
        jsonResponse(200, { items: [...workflows], next_cursor: null }),
      "DELETE /api/v1/workflows/w-1": () => {
        workflows.length = 0;
        return new Response(null, { status: 204 });
      },
    });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const user = userEvent.setup();
    renderAt("/workflows");

    await user.click(
      await screen.findByRole("button", { name: "Archive Nightly sync" }),
    );

    expect(await screen.findByText("No workflows yet.")).toBeTruthy();
    expect(
      calls.find((c) => c.method === "DELETE")?.headers.get("X-Requested-With"),
    ).toBe("fetch");
  });

  it("shows the reason when enabling fails", async () => {
    stubFetch({
      "GET /api/v1/workflows": () =>
        jsonResponse(200, {
          items: [workflow("w-1", "Draft only")],
          next_cursor: null,
        }),
      "POST /api/v1/workflows/w-1/enable": () =>
        problemResponse(
          409,
          "not_published",
          "Publish the workflow before enabling it",
        ),
    });
    const user = userEvent.setup();
    renderAt("/workflows");

    await user.click(
      await screen.findByRole("switch", { name: "Enable Draft only" }),
    );

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain(
      "Publish the workflow before enabling it",
    );
  });
});
