import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../api/queryClient";
import type { Account, Workflow } from "../api/types";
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

const WORKFLOW: Workflow = {
  id: "wf1",
  name: "Nightly sync",
  draft: { schema_version: 1, nodes: [], edges: [] },
  enabled: true,
  archived_at: null,
  active_version_id: "v2",
  max_concurrent_runs: null,
  on_limit: "queue",
  run_timeout_s: null,
  created_at: "2026-12-06T00:00:00Z",
  updated_at: "2026-12-06T00:00:00Z",
};

interface StubVersion {
  id: string;
  version_no: number;
  created_by: string | null;
  created_by_email: string | null;
  created_at: string;
}

const VERSIONS: StubVersion[] = [
  {
    id: "v2",
    version_no: 2,
    created_by: "u1",
    created_by_email: "ada@example.com",
    created_at: "2026-12-05T10:00:00Z",
  },
  {
    id: "v1",
    version_no: 1,
    created_by: "u2",
    created_by_email: "grace@example.com",
    created_at: "2026-12-04T09:00:00Z",
  },
];

function listing(items: StubVersion[]) {
  return {
    items: items.map((version) => ({
      ...version,
      workflow_id: "wf1",
      kind: "published",
      content_hash: `hash-${version.id}`,
      is_active: version.id === "v2",
    })),
    next_cursor: null,
  };
}

function renderVersions() {
  const router = createMemoryRouter(routes, {
    initialEntries: ["/workflows/wf1/versions"],
  });
  render(
    <QueryClientProvider client={createQueryClient()}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}

function stubVersions(
  role: Account["role"],
  options: {
    rollback?: (call: FetchCall) => Response;
    versions?: StubVersion[];
  } = {},
) {
  return stubFetch({
    "GET /api/v1/auth/me": () => jsonResponse(200, account(role)),
    "GET /api/v1/workflows/wf1": () => jsonResponse(200, WORKFLOW),
    "GET /api/v1/workflows/wf1/versions": () =>
      jsonResponse(200, listing(options.versions ?? VERSIONS)),
    "POST /api/v1/workflows/wf1/rollback":
      options.rollback ??
      (() => jsonResponse(200, { ...WORKFLOW, active_version_id: "v1" })),
  });
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("version history", () => {
  it("lists published versions newest first with number, author, time and the active one", async () => {
    stubVersions("owner");
    renderVersions();

    const rows = await screen.findAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain("Version 2");
    expect(rows[0].textContent).toContain("ada@example.com");
    expect(rows[0].textContent).toContain("Active");
    expect(rows[1].textContent).toContain("Version 1");
    expect(rows[1].textContent).toContain("grace@example.com");
    expect(rows[1].textContent).not.toContain("Active");
  });

  it("says when an author is no longer known", async () => {
    stubVersions("owner", {
      versions: [
        {
          id: "v2",
          version_no: 2,
          created_by: null,
          created_by_email: null,
          created_at: "2026-12-05T10:00:00Z",
        },
      ],
    });
    renderVersions();

    const row = (await screen.findAllByRole("listitem"))[0];
    expect(row.textContent).toContain("Unknown author");
  });

  it("offers rollback on the older versions only, to editors", async () => {
    stubVersions("editor");
    renderVersions();

    await screen.findByText("Version 1");
    const buttons = screen.getAllByRole("button", {
      name: /roll back to this version/i,
    });
    expect(buttons).toHaveLength(1);
    expect(
      within(
        screen.getByText("Version 1").closest("li") as HTMLElement,
      ).getByRole("button", { name: /roll back to this version/i }),
    ).not.toBeNull();
  });

  it("offers no rollback to viewers", async () => {
    stubVersions("viewer");
    renderVersions();

    await screen.findByText("Version 1");
    expect(screen.queryByRole("button", { name: /roll back/i })).toBeNull();
  });
});

describe("rolling back", () => {
  it("re-publishes the chosen version after the author confirms", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const calls = stubVersions("owner");
    renderVersions();
    const user = userEvent.setup();

    await user.click(
      await screen.findByRole("button", { name: /roll back to this version/i }),
    );

    expect(window.confirm).toHaveBeenCalledTimes(1);
    const rollback = calls.find((call) => call.method === "POST");
    expect(rollback?.url).toContain("/api/v1/workflows/wf1/rollback");
    expect(rollback?.body).toEqual({ version_id: "v1" });
  });

  it("does nothing when the author cancels the confirmation", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(false);
    const calls = stubVersions("owner");
    renderVersions();
    const user = userEvent.setup();

    await user.click(
      await screen.findByRole("button", { name: /roll back to this version/i }),
    );

    expect(window.confirm).toHaveBeenCalledTimes(1);
    expect(calls.some((call) => call.method === "POST")).toBe(false);
  });

  it("shows the server's refusal and keeps the list", async () => {
    vi.spyOn(window, "confirm").mockReturnValue(true);
    stubVersions("owner", {
      rollback: () =>
        problemResponse(404, "not_found", "Workflow version not found"),
    });
    renderVersions();
    const user = userEvent.setup();

    await user.click(
      await screen.findByRole("button", { name: /roll back to this version/i }),
    );

    expect((await screen.findByRole("alert")).textContent).toContain(
      "Workflow version not found",
    );
    expect(screen.getByText("Version 2")).not.toBeNull();
  });
});
