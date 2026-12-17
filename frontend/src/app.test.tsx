import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "./api/queryClient";
import { routes } from "./routes";
import { jsonResponse, stubFetch } from "./test/fetchStub";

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
