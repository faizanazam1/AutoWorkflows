import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "./api/queryClient";
import type { Account, Workflow } from "./api/types";
import { routes } from "./routes";
import { jsonResponse, problemResponse, stubFetch } from "./test/fetchStub";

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

const GUEST: Account = {
  user: { id: "g1", email: null, email_verified: false, is_guest: true },
  workspace: {
    id: "gw1",
    name: "Demo Workspace",
    kind: "guest",
    last_activity_at: "2026-12-06T00:00:00Z",
  },
  role: "owner",
};

const UNVERIFIED: Account = {
  ...ACCOUNT,
  user: { ...ACCOUNT.user, email_verified: false },
};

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
});

describe("log in", () => {
  it("redirects into the app shell and shows the workspace name", async () => {
    const calls = stubFetch({
      "POST /api/v1/auth/login": () => jsonResponse(200, ACCOUNT),
      "GET /api/v1/auth/me": () => jsonResponse(200, ACCOUNT),
      "GET /api/v1/workflows": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const user = userEvent.setup();
    const router = renderAt("/login");

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "correct horse battery");
    await user.click(screen.getByRole("button", { name: "Log in" }));

    expect(
      await screen.findByRole("heading", { name: "Workflows" }),
    ).toBeTruthy();
    expect(router.state.location.pathname).toBe("/workflows");
    expect(screen.getByText("Ada Workspace")).toBeTruthy();
    const login = calls.find((c) => c.method === "POST");
    expect(new URL(login?.url ?? "").pathname).toBe("/api/v1/auth/login");
    expect(login?.body).toEqual({
      email: "ada@example.com",
      password: "correct horse battery",
    });
  });

  it("shows the problem title on a failed login and stays on the page", async () => {
    stubFetch({
      "POST /api/v1/auth/login": () =>
        problemResponse(
          401,
          "invalid_credentials",
          "Email or password is incorrect",
        ),
    });
    const user = userEvent.setup();
    const router = renderAt("/login");

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.type(screen.getByLabelText("Password"), "wrong");
    await user.click(screen.getByRole("button", { name: "Log in" }));

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain(
      "Email or password is incorrect",
    );
    expect(router.state.location.pathname).toBe("/login");
  });

  it("sends an expired session to the login page", async () => {
    stubFetch({
      "GET /api/v1/auth/me": () =>
        problemResponse(401, "unauthenticated", "Authentication required"),
    });

    const router = renderAt("/workflows");

    expect(await screen.findByRole("heading", { name: "Log in" })).toBeTruthy();
    expect(router.state.location.pathname).toBe("/login");
    expect(router.state.location.search).toBe("?next=%2Fworkflows");
  });

  it("starts a guest session from Try the demo", async () => {
    const calls = stubFetch({
      "POST /api/v1/auth/guest": () => jsonResponse(201, GUEST),
      "GET /api/v1/auth/me": () => jsonResponse(200, GUEST),
      "GET /api/v1/workflows": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const user = userEvent.setup();
    renderAt("/login");

    await user.click(screen.getByRole("button", { name: "Try the demo" }));

    expect(
      await screen.findByRole("heading", { name: "Workflows" }),
    ).toBeTruthy();
    expect(screen.getByText("Demo Workspace")).toBeTruthy();
    expect(
      calls.find((c) => c.method === "POST")?.headers.get("X-Requested-With"),
    ).toBe("fetch");
  });
});

describe("workflows", () => {
  it("creates a workflow with the CSRF header and shows it in the list", async () => {
    const workflows: Workflow[] = [];
    const calls = stubFetch({
      "GET /api/v1/auth/me": () => jsonResponse(200, ACCOUNT),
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
      "GET /api/v1/auth/me": () => jsonResponse(200, ACCOUNT),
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
      "GET /api/v1/auth/me": () => jsonResponse(200, ACCOUNT),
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
      await screen.findByRole("button", { name: "Enable Draft only" }),
    );

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain(
      "Publish the workflow before enabling it",
    );
  });
});

describe("log out", () => {
  it("log out everywhere ends the session and returns to the login page", async () => {
    const calls = stubFetch({
      "GET /api/v1/auth/me": () => jsonResponse(200, ACCOUNT),
      "GET /api/v1/workflows": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
      "POST /api/v1/auth/logout-all": () => new Response(null, { status: 204 }),
    });
    const user = userEvent.setup();
    const router = renderAt("/workflows");

    await user.click(
      await screen.findByRole("button", { name: "Log out everywhere" }),
    );

    expect(await screen.findByRole("heading", { name: "Log in" })).toBeTruthy();
    expect(router.state.location.pathname).toBe("/login");
    expect(
      calls
        .find((c) => c.url.endsWith("/auth/logout-all"))
        ?.headers.get("X-Requested-With"),
    ).toBe("fetch");
  });
});

describe("email verification", () => {
  it("prompts an unverified account to resend the email", async () => {
    const calls = stubFetch({
      "GET /api/v1/auth/me": () => jsonResponse(200, UNVERIFIED),
      "GET /api/v1/workflows": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
      "POST /api/v1/auth/resend-verification": () =>
        jsonResponse(202, { verification_sent: true }),
    });
    const user = userEvent.setup();
    renderAt("/workflows");

    await user.click(
      await screen.findByRole("button", { name: "Resend verification email" }),
    );

    expect(await screen.findByText("Verification email sent.")).toBeTruthy();
    expect(
      calls.find((c) => c.method === "POST")?.headers.get("X-Requested-With"),
    ).toBe("fetch");
  });

  it("confirms the email when opened from the link", async () => {
    const calls = stubFetch({
      "POST /api/v1/auth/verify-email": () =>
        jsonResponse(200, { email_verified: true }),
    });
    renderAt("/verify-email?token=abc123");

    expect(await screen.findByText("Your email is verified.")).toBeTruthy();
    expect(calls[0]?.body).toEqual({ token: "abc123" });
  });
});

describe("password reset", () => {
  it("shows the server's neutral message after a reset request", async () => {
    stubFetch({
      "POST /api/v1/auth/password-reset/request": () =>
        jsonResponse(202, {
          status: "If that address has an account, we've sent a reset link.",
        }),
    });
    const user = userEvent.setup();
    renderAt("/reset-password");

    await user.type(screen.getByLabelText("Email"), "ada@example.com");
    await user.click(screen.getByRole("button", { name: "Send reset link" }));

    expect(
      await screen.findByText(/If that address has an account/),
    ).toBeTruthy();
  });

  it("sets a new password from the emailed link", async () => {
    const calls = stubFetch({
      "POST /api/v1/auth/password-reset/confirm": () =>
        jsonResponse(200, { password_reset: true }),
    });
    const user = userEvent.setup();
    renderAt("/reset-password?token=t0k3n");

    await user.type(
      screen.getByLabelText("New password"),
      "a brand new password",
    );
    await user.click(screen.getByRole("button", { name: "Set new password" }));

    expect(
      await screen.findByText("Your password has been changed."),
    ).toBeTruthy();
    expect(calls[0]?.body).toEqual({
      token: "t0k3n",
      new_password: "a brand new password",
    });
  });
});
