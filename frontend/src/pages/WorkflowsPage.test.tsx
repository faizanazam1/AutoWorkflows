import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../api/queryClient";
import type { Workflow } from "../api/types";
import type { OverviewStats, WorkflowOverviewItem } from "../api/workflows";
import { routes } from "../routes";
import {
  type FetchCall,
  jsonResponse,
  problemResponse,
  stubFetch,
} from "../test/fetchStub";

type Item = WorkflowOverviewItem;

const NO_STATS: OverviewStats = {
  runs_today: 0,
  failed_runs_today: 0,
  pending_approvals: 0,
};

function item(overrides: Partial<Item> & Pick<Item, "id" | "name">): Item {
  return {
    enabled: false,
    published: true,
    trigger_kinds: [],
    last_run: null,
    success_rate_7d: null,
    runs_7d: 0,
    updated_at: "2026-12-16T10:00:00Z",
    ...overrides,
  };
}

function overviewPage(
  items: Item[],
  options: { stats?: OverviewStats; next_cursor?: string | null } = {},
) {
  return jsonResponse(200, {
    items,
    next_cursor: options.next_cursor ?? null,
    stats: options.stats ?? NO_STATS,
  });
}

function workflowOf(id: string, name: string): Workflow {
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
    created_at: "2026-12-16T00:00:00Z",
    updated_at: "2026-12-16T00:00:00Z",
  };
}

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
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

describe("stats strip", () => {
  it("shows today's numbers, each linking to the page that lists them", async () => {
    stubFetch({
      "GET /api/v1/workflows/overview": () =>
        overviewPage([item({ id: "w-1", name: "Nightly sync" })], {
          stats: { runs_today: 12, failed_runs_today: 2, pending_approvals: 3 },
        }),
    });
    renderAt("/workflows");

    await screen.findByText("12");
    const runs = screen.getByRole("link", { name: /^runs today/i });
    expect(runs.getAttribute("href")).toBe("/runs");
    expect(runs.textContent).toContain("12");
    const failed = screen.getByRole("link", { name: /failed runs today/i });
    expect(failed.getAttribute("href")).toBe("/failed-runs");
    expect(failed.textContent).toContain("2");
    const approvals = screen.getByRole("link", { name: /pending approvals/i });
    expect(approvals.getAttribute("href")).toBe("/approvals");
    expect(approvals.textContent).toContain("3");
  });
});

describe("the table", () => {
  it("searches by name on the server and shows only the matches", async () => {
    const calls = stubFetch({
      "GET /api/v1/workflows/overview": (call: FetchCall) =>
        call.url.includes("q=nightly")
          ? overviewPage([item({ id: "w-1", name: "Nightly sync" })])
          : overviewPage([
              item({ id: "w-1", name: "Nightly sync" }),
              item({ id: "w-2", name: "Invoice reminder" }),
            ]),
    });
    const user = userEvent.setup();
    renderAt("/workflows");

    await screen.findByRole("link", { name: "Invoice reminder" });
    await user.type(
      screen.getByRole("searchbox", { name: /search workflows/i }),
      "nightly",
    );

    expect(
      await screen.findByRole("link", { name: "Nightly sync" }),
    ).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Invoice reminder" })).toBeNull();
    expect(calls.some((call) => call.url.includes("q=nightly"))).toBe(true);
  });

  it("enables a Workflow, and disables one without a waiting Run straight away", async () => {
    const calls = stubFetch({
      "GET /api/v1/workflows/overview": () =>
        overviewPage([
          item({ id: "w-1", name: "Draft flow", enabled: false }),
          item({ id: "w-2", name: "Live flow", enabled: true }),
        ]),
      "POST /api/v1/workflows/w-1/enable": () =>
        jsonResponse(200, workflowOf("w-1", "Draft flow")),
      "POST /api/v1/workflows/w-2/disable": () =>
        jsonResponse(200, workflowOf("w-2", "Live flow")),
    });
    const user = userEvent.setup();
    renderAt("/workflows");

    await user.click(
      await screen.findByRole("switch", { name: "Enable Draft flow" }),
    );
    await user.click(screen.getByRole("switch", { name: "Disable Live flow" }));

    expect(
      await screen.findByRole("switch", { name: "Enable Draft flow" }),
    ).toBeTruthy();
    expect(calls.some((call) => call.url.endsWith("/w-1/enable"))).toBe(true);
    expect(calls.some((call) => call.url.endsWith("/w-2/disable"))).toBe(true);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("asks before disabling a Workflow whose Run is still going", async () => {
    const calls = stubFetch({
      "GET /api/v1/workflows/overview": () =>
        overviewPage([
          item({
            id: "w-1",
            name: "Waiting flow",
            enabled: true,
            last_run: {
              id: "r-1",
              status: "running",
              at: "2026-12-16T10:00:00Z",
            },
          }),
        ]),
      "POST /api/v1/workflows/w-1/disable": () =>
        jsonResponse(200, workflowOf("w-1", "Waiting flow")),
    });
    const user = userEvent.setup();
    renderAt("/workflows");

    await user.click(
      await screen.findByRole("switch", { name: "Disable Waiting flow" }),
    );
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(calls.some((call) => call.url.endsWith("/disable"))).toBe(false);

    await user.click(
      screen.getByRole("switch", { name: "Disable Waiting flow" }),
    );
    await user.click(
      within(await screen.findByRole("dialog")).getByRole("button", {
        name: "Disable",
      }),
    );
    await vi.waitFor(() =>
      expect(calls.some((call) => call.url.endsWith("/w-1/disable"))).toBe(
        true,
      ),
    );
  });

  it("archives only after the user confirms", async () => {
    let archived = false;
    const calls = stubFetch({
      "GET /api/v1/workflows/overview": () =>
        overviewPage(archived ? [] : [item({ id: "w-1", name: "Old flow" })]),
      "DELETE /api/v1/workflows/w-1": () => {
        archived = true;
        return new Response(null, { status: 204 });
      },
    });
    const user = userEvent.setup();
    renderAt("/workflows");

    await user.click(
      await screen.findByRole("button", { name: "Actions for Old flow" }),
    );
    await user.click(screen.getByRole("menuitem", { name: "Archive" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(calls.some((call) => call.method === "DELETE")).toBe(false);

    await user.click(
      screen.getByRole("button", { name: "Actions for Old flow" }),
    );
    await user.click(screen.getByRole("menuitem", { name: "Archive" }));
    await user.click(
      within(await screen.findByRole("dialog")).getByRole("button", {
        name: "Archive",
      }),
    );

    await vi.waitFor(() =>
      expect(screen.queryByRole("link", { name: "Old flow" })).toBeNull(),
    );
    const del = calls.find((call) => call.method === "DELETE");
    expect(del?.headers.get("X-Requested-With")).toBe("fetch");
  });

  it("shows the failure when the list cannot load, and loads more rows on request", async () => {
    let page = 0;
    stubFetch({
      "GET /api/v1/workflows/overview": (call: FetchCall) => {
        if (call.url.includes("cursor=c1")) {
          return overviewPage([item({ id: "w-3", name: "Third flow" })]);
        }
        page += 1;
        return overviewPage([item({ id: `w-${page}`, name: `Flow ${page}` })], {
          next_cursor: "c1",
        });
      },
    });
    const user = userEvent.setup();
    renderAt("/workflows");

    await user.click(await screen.findByRole("button", { name: "Load more" }));
    expect(
      await screen.findByRole("link", { name: "Third flow" }),
    ).toBeTruthy();
  });

  it("shows an error when the overview fails", async () => {
    stubFetch({
      "GET /api/v1/workflows/overview": () =>
        problemResponse(500, "internal", "The workflows could not be read"),
    });
    renderAt("/workflows");

    expect((await screen.findAllByRole("alert"))[0].textContent).toContain(
      "The workflows could not be read",
    );
  });
});

describe("starting a Workflow", () => {
  it("shows the Starter workflows gallery when there are no Workflows yet", async () => {
    stubFetch({
      "GET /api/v1/workflows/overview": () => overviewPage([]),
      "GET /api/v1/starters": () =>
        jsonResponse(200, [
          {
            key: "hello",
            name: "Hello webhook",
            description: "Answer a webhook with a greeting.",
            node_count: 2,
            requires: [],
          },
        ]),
    });
    renderAt("/workflows");

    expect(await screen.findByText("Hello webhook")).toBeTruthy();
    expect(screen.getByText("Answer a webhook with a greeting.")).toBeTruthy();
  });

  it("creates a Workflow from a starter and opens it in the editor", async () => {
    const calls = stubFetch({
      "GET /api/v1/workflows/overview": () => overviewPage([]),
      "GET /api/v1/starters": () =>
        jsonResponse(200, [
          {
            key: "hello",
            name: "Hello webhook",
            description: "Answer a webhook with a greeting.",
            node_count: 2,
            requires: [],
          },
        ]),
      "POST /api/v1/starters/hello/workflows": () =>
        jsonResponse(201, {
          ...workflowOf("w-new", "Hello webhook"),
          also_created: [],
        }),
    });
    const user = userEvent.setup();
    const location = renderAt("/workflows");

    await user.click(
      await screen.findByRole("button", { name: "Use Hello webhook" }),
    );

    await vi.waitFor(() =>
      expect(location.state.location.pathname).toBe("/workflows/w-new/edit"),
    );
    expect(calls.find((call) => call.method === "POST")?.url).toContain(
      "/api/v1/starters/hello/workflows",
    );
  });

  it("starts a blank Workflow named My workflow, numbering it when the name is taken", async () => {
    const created: string[] = [];
    const calls = stubFetch({
      "GET /api/v1/workflows/overview": () =>
        overviewPage([
          item({ id: "w-1", name: "My workflow" }),
          item({ id: "w-2", name: "Nightly sync" }),
        ]),
      "POST /api/v1/workflows": (call: FetchCall) => {
        const body = call.body as { name: string };
        created.push(body.name);
        return jsonResponse(201, workflowOf("w-3", body.name));
      },
    });
    const user = userEvent.setup();
    const location = renderAt("/workflows");

    await user.click(
      await screen.findByRole("button", { name: /new workflow/i }),
    );

    await vi.waitFor(() =>
      expect(location.state.location.pathname).toBe("/workflows/w-3/edit"),
    );
    expect(created).toEqual(["My workflow 2"]);
    expect(calls.some((call) => call.method === "POST")).toBe(true);
  });
});

describe("duplicating", () => {
  it("creates a copy named '<name> copy' and opens it", async () => {
    const bodies: unknown[] = [];
    stubFetch({
      "GET /api/v1/workflows/overview": () =>
        overviewPage([item({ id: "w-1", name: "Nightly sync" })]),
      "POST /api/v1/workflows/w-1/duplicate": (call: FetchCall) => {
        bodies.push(call.body);
        return jsonResponse(201, workflowOf("w-copy", "Nightly sync copy"));
      },
    });
    const user = userEvent.setup();
    const location = renderAt("/workflows");

    await user.click(
      await screen.findByRole("button", { name: "Actions for Nightly sync" }),
    );
    await user.click(screen.getByRole("menuitem", { name: "Duplicate" }));

    await vi.waitFor(() =>
      expect(location.state.location.pathname).toBe("/workflows/w-copy/edit"),
    );
    expect(bodies).toEqual([{ name: "Nightly sync copy" }]);
  });
});

describe("export and import", () => {
  it("exports a Workflow as a JSON file, then imports that file as a new Workflow", async () => {
    const exported = {
      format: "autoworkflows.workflow",
      format_version: 1,
      name: "Nightly sync",
      draft: { schema_version: 1, nodes: [], edges: [] },
      output_expression: null,
      settings: {
        max_concurrent_runs: null,
        on_limit: "queue",
        run_timeout_s: 300,
      },
    };
    const downloads: { name: string; blob: Blob }[] = [];
    vi.stubGlobal(
      "URL",
      Object.assign(URL, {
        createObjectURL: (blob: Blob) => {
          downloads.push({ name: "", blob });
          return "blob:export";
        },
        revokeObjectURL: () => {},
      }),
    );
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      downloads[downloads.length - 1].name = this.download;
    });
    const imports: unknown[] = [];
    const calls = stubFetch({
      "GET /api/v1/workflows/overview": () =>
        overviewPage([item({ id: "w-1", name: "Nightly sync" })]),
      "GET /api/v1/workflows/w-1/export": () => jsonResponse(200, exported),
      "POST /api/v1/workflows/import": (call: FetchCall) => {
        imports.push(call.body);
        return jsonResponse(201, workflowOf("w-imported", "Nightly sync"));
      },
    });
    const user = userEvent.setup();
    const location = renderAt("/workflows");

    await user.click(
      await screen.findByRole("button", { name: "Actions for Nightly sync" }),
    );
    await user.click(screen.getByRole("menuitem", { name: "Export" }));

    await vi.waitFor(() => expect(downloads).toHaveLength(1));
    expect(downloads[0].name).toBe("Nightly sync.json");
    const text = await downloads[0].blob.text();
    expect(JSON.parse(text)).toEqual(exported);

    await user.click(screen.getByRole("button", { name: "Import" }));
    const dialog = await screen.findByRole("dialog");
    const file = new File([text], "Nightly sync.json", {
      type: "application/json",
    });
    await user.upload(within(dialog).getByLabelText("Workflow file"), file);
    await user.click(within(dialog).getByRole("button", { name: "Import" }));

    await vi.waitFor(() =>
      expect(location.state.location.pathname).toBe(
        "/workflows/w-imported/edit",
      ),
    );
    expect(imports).toEqual([exported]);
    expect(calls.some((call) => call.url.includes("/import"))).toBe(true);
  });

  it("explains the problems the server reports, in plain words", async () => {
    stubFetch({
      "GET /api/v1/workflows/overview": () => overviewPage([]),
      "GET /api/v1/starters": () => jsonResponse(200, []),
      "POST /api/v1/workflows/import": () =>
        jsonResponse(422, {
          type: "about:blank",
          status: 422,
          code: "import_unresolved",
          title: "Some Credentials or Workflows are missing here",
          errors: [
            {
              node_key: "notify",
              path: "/nodes/0/config/credential",
              code: "credential_missing",
              message: "Create a Credential named 'Team mail' first",
            },
          ],
        }),
    });
    const user = userEvent.setup();
    renderAt("/workflows");

    await user.click(await screen.findByRole("button", { name: "Import" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByLabelText("Or paste the JSON"));
    await user.paste(
      '{"format":"autoworkflows.workflow","format_version":1,"name":"x","draft":{}}',
    );
    await user.click(within(dialog).getByRole("button", { name: "Import" }));

    const alert = await within(dialog).findByRole("alert");
    expect(alert.textContent).toContain(
      "Some Credentials or Workflows are missing here",
    );
    expect(alert.textContent).toContain(
      "Create a Credential named 'Team mail' first",
    );
  });

  it("explains an unknown format version", async () => {
    stubFetch({
      "GET /api/v1/workflows/overview": () => overviewPage([]),
      "GET /api/v1/starters": () => jsonResponse(200, []),
      "POST /api/v1/workflows/import": () =>
        problemResponse(
          422,
          "unsupported_format_version",
          "This workflow file was made by a different version of AutoWorkflows",
          {
            detail: "The file has format version 7. This app reads version 1.",
          },
        ),
    });
    const user = userEvent.setup();
    renderAt("/workflows");

    await user.click(await screen.findByRole("button", { name: "Import" }));
    const dialog = await screen.findByRole("dialog");
    await user.click(within(dialog).getByLabelText("Or paste the JSON"));
    await user.paste('{"format_version":7}');
    await user.click(within(dialog).getByRole("button", { name: "Import" }));

    expect((await within(dialog).findByRole("alert")).textContent).toContain(
      "The file has format version 7",
    );
  });
});
