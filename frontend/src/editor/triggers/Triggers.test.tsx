import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ReactFlow, ReactFlowProvider } from "@xyflow/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../../api/queryClient";
import type { Trigger } from "../../api/triggers";
import type { Draft, Workflow } from "../../api/types";
import { TooltipProvider } from "../../components/ui/tooltip";
import {
  type FetchCall,
  jsonResponse,
  problemResponse,
  stubFetch,
} from "../../test/fetchStub";
import type { DraftStore } from "../store/draftStore";
import { EditorProvider, useEditor } from "../store/EditorProvider";
import { TriggerCard } from "./TriggerCard";
import { type TriggerCanvas, useTriggerCanvas } from "./useTriggerCanvas";

const DRAFT: Draft = {
  schema_version: 1,
  nodes: [
    {
      key: "a",
      type: "transform",
      type_version: 1,
      config: {},
      ui: { x: 400, y: 100 },
    },
    {
      key: "b",
      type: "transform",
      type_version: 1,
      config: {},
      ui: { x: 700, y: 100 },
    },
  ],
  edges: [{ id: "e1", from: "a", port: "main", to: "b" }],
};

function workflow(published: boolean): Workflow {
  return {
    id: "wf1",
    name: "Nightly sync",
    draft: DRAFT,
    draft_issues: [],
    enabled: false,
    archived_at: null,
    active_version_id: published ? "v1" : null,
    max_concurrent_runs: null,
    on_limit: "queue",
    run_timeout_s: null,
    created_at: "2026-12-06T00:00:00Z",
    updated_at: "2026-12-06T00:00:00Z",
  };
}

function trigger(extra: Partial<Trigger>): Trigger {
  return {
    id: "t1",
    workflow_id: "wf1",
    kind: "webhook",
    config: {},
    url: "http://localhost:8000/hooks/AbCdEfGh1234567890",
    next_fire_at: null,
    consecutive_failures: 0,
    disabled_reason: null,
    created_at: "2026-12-06T00:00:00Z",
    updated_at: "2026-12-06T00:00:00Z",
    ...extra,
  };
}

const probe: { store: DraftStore | null; canvas: TriggerCanvas | null } = {
  store: null,
  canvas: null,
};

/** Draws the Trigger cards through React Flow the way the canvas does. */
function Harness() {
  probe.store = useEditor().store;
  const canvas = useTriggerCanvas();
  probe.canvas = canvas;
  return (
    <div style={{ width: 1000, height: 600 }}>
      <ReactFlow
        nodes={canvas.nodes}
        edges={[]}
        nodeTypes={{ triggerCard: TriggerCard }}
        proOptions={{ hideAttribution: true }}
      />
    </div>
  );
}

function renderCards(published = false) {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <TooltipProvider>
          <ReactFlowProvider>
            <EditorProvider workflow={workflow(published)} nodeTypes={[]}>
              <Harness />
            </EditorProvider>
          </ReactFlowProvider>
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

function stubTriggers(
  initial: Trigger[],
  extra: Record<string, (call: FetchCall) => Response> = {},
) {
  let items = initial;
  const calls = stubFetch({
    "GET /api/v1/workflows/wf1/triggers": () =>
      jsonResponse(200, { items, next_cursor: null }),
    "POST /api/v1/workflows/wf1/triggers": (call) => {
      const body = call.body as {
        kind: Trigger["kind"];
        config: Record<string, unknown>;
      };
      const created = trigger({
        id: `t${items.length + 10}`,
        kind: body.kind,
        config: body.config,
        url:
          body.kind === "webhook"
            ? "http://localhost:8000/hooks/FreshToken0987654321"
            : null,
      });
      items = [created, ...items];
      return jsonResponse(201, created);
    },
    ...extra,
  });
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

function card(selector: string) {
  const element = document.querySelector(selector);
  if (!element) throw new Error(`No card for ${selector}`);
  return element as HTMLElement;
}

async function openAddMenu(user: ReturnType<typeof userEvent.setup>) {
  await user.click(
    await screen.findByRole(
      "button",
      { name: "Add trigger" },
      { timeout: 3000 },
    ),
  );
}

describe("Trigger cards", () => {
  it("shows a card per Trigger with its icon, kind and one-line summary, left of the Root Nodes", async () => {
    stubTriggers([
      trigger({ id: "t1", kind: "webhook" }),
      trigger({
        id: "t2",
        kind: "cron",
        url: null,
        config: { expression: "0 9 * * 1-5", timezone: "UTC" },
      }),
      trigger({
        id: "t3",
        kind: "poll",
        url: null,
        config: { request: { url: "https://api.example.com/items" } },
      }),
    ]);
    renderCards();

    await waitFor(() =>
      expect(document.querySelectorAll("[data-trigger-id]")).toHaveLength(4),
    );
    expect(card('[data-trigger-id="t1"]').textContent).toContain(
      "/hooks/AbCd...",
    );
    // The full token is never part of a card.
    expect(document.body.textContent).not.toContain("AbCdEfGh1234567890");
    expect(card('[data-trigger-id="t2"]').textContent).toContain(
      "At 09:00, on Monday to Friday",
    );
    expect(card('[data-trigger-id="t3"]').textContent).toContain(
      "https://api.example.com/items",
    );
    expect(card('[data-trigger-id="manual"]').textContent).toContain("Manual");

    // To the left of the Root Node (a, at x = 400), and never part of the Draft.
    for (const node of probe.canvas?.nodes ?? []) {
      expect(node.position.x).toBeLessThan(400);
    }
    expect(probe.store?.getState().draft).toEqual(DRAFT);
  });

  it("shows a disabled badge with the reason when a Trigger switched itself off, and can turn it back on", async () => {
    const calls = stubTriggers(
      [
        trigger({
          id: "t3",
          kind: "poll",
          url: null,
          config: { request: { url: "https://api.example.com/items" } },
          disabled_reason: "too_many_failures",
        }),
      ],
      {
        "PATCH /api/v1/triggers/t3": () =>
          jsonResponse(200, trigger({ id: "t3", kind: "poll", url: null })),
      },
    );
    const user = userEvent.setup();
    renderCards();

    const polling = await waitFor(() => card('[data-trigger-id="t3"]'));
    expect(within(polling).getByText("Disabled")).toBeTruthy();
    expect(within(polling).getByText("Too many failures")).toBeTruthy();

    await user.click(within(polling).getByLabelText("Polling trigger enabled"));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "PATCH")).toBe(true),
    );
    expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({
      config: { request: { url: "https://api.example.com/items" } },
    });
  });

  it("remembers a dragged card in the view state, not in the Draft", async () => {
    stubTriggers([]);
    renderCards();
    await waitFor(() => expect(probe.canvas?.nodes).toHaveLength(1));

    act(() =>
      probe.canvas?.onPositionChange("trigger:manual", { x: -50, y: 20 }),
    );

    expect(probe.store?.getState().view.triggerPositions.manual).toEqual({
      x: -50,
      y: 20,
    });
    expect(probe.store?.getState().draft).toEqual(DRAFT);
    await waitFor(() =>
      expect(probe.canvas?.nodes[0]?.position).toEqual({ x: -50, y: 20 }),
    );
  });
});

describe("adding Triggers", () => {
  it("offers webhook, schedule and polling", async () => {
    stubTriggers([]);
    const user = userEvent.setup();
    renderCards();
    await openAddMenu(user);

    const list = await screen.findByRole("list", { name: "Trigger kinds" });
    expect(
      within(list)
        .getAllByRole("button")
        .map((b) => b.textContent),
    ).toEqual([
      "WebhookCalled by another service",
      "ScheduleOn a cron schedule",
      "PollingChecks a URL for new items",
    ]);
  });

  it("creates a webhook, shows its URL with copy once, then hides the token", async () => {
    const calls = stubTriggers([]);
    const user = userEvent.setup();
    renderCards();
    await openAddMenu(user);
    await user.click(await screen.findByRole("button", { name: /Webhook/ }));

    const dialog = await screen.findByRole("dialog");
    await user.click(
      within(dialog).getByRole("button", { name: "Create webhook" }),
    );

    const url = await within(dialog).findByLabelText("Webhook URL");
    expect((url as HTMLInputElement).value).toBe(
      "http://localhost:8000/hooks/FreshToken0987654321",
    );
    await user.click(
      within(dialog).getByRole("button", { name: "Copy webhook URL" }),
    );
    expect(await navigator.clipboard.readText()).toBe(
      "http://localhost:8000/hooks/FreshToken0987654321",
    );
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      kind: "webhook",
      config: { dedupe_on_body: false },
    });

    await user.click(within(dialog).getByRole("button", { name: "Done" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

    // Opening it again shows the URL with the token hidden, and Copy is off.
    await user.click(
      await screen.findByRole("button", { name: "Edit Webhook trigger" }),
    );
    const again = await screen.findByLabelText("Webhook URL");
    expect((again as HTMLInputElement).value).not.toContain(
      "FreshToken0987654321",
    );
    expect(
      (
        screen.getByRole("button", {
          name: "Copy webhook URL",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
  });

  it("rotates the token and shows the new URL once", async () => {
    stubTriggers([trigger({ id: "t1" })], {
      "POST /api/v1/triggers/t1/rotate": () =>
        jsonResponse(
          200,
          trigger({
            id: "t1",
            url: "http://localhost:8000/hooks/RotatedToken1111111111",
          }),
        ),
    });
    const user = userEvent.setup();
    renderCards();
    await user.click(
      await screen.findByRole(
        "button",
        { name: "Edit Webhook trigger" },
        { timeout: 3000 },
      ),
    );
    const dialog = await screen.findByRole("dialog");

    await user.click(
      within(dialog).getByRole("button", { name: "Rotate token" }),
    );

    expect(
      (
        (await within(dialog).findByLabelText(
          "Webhook URL",
        )) as HTMLInputElement
      ).value,
    ).toContain("RotatedToken1111111111");
  });

  it("creates a schedule with a plain-words preview and the next five fire times", async () => {
    const calls = stubTriggers([]);
    const user = userEvent.setup();
    renderCards();
    await openAddMenu(user);
    await user.click(await screen.findByRole("button", { name: /Schedule/ }));

    const dialog = await screen.findByRole("dialog");
    const cron = within(dialog).getByLabelText("Cron expression");
    await user.clear(cron);
    await user.type(cron, "30 8 * * 1-5");
    const zone = within(dialog).getByLabelText("Timezone");
    await user.clear(zone);
    await user.type(zone, "Europe/Berlin");

    const preview = within(dialog).getByRole("region", {
      name: "Schedule preview",
    });
    expect(
      within(preview).getByText("At 08:30, on Monday to Friday"),
    ).toBeTruthy();
    expect(within(preview).getAllByRole("listitem")).toHaveLength(5);

    await user.click(
      within(dialog).getByRole("button", { name: "Create schedule" }),
    );
    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST")?.body).toEqual({
        kind: "cron",
        config: { expression: "30 8 * * 1-5", timezone: "Europe/Berlin" },
      }),
    );
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("explains an invalid expression, and shows the server's message when it refuses one", async () => {
    stubTriggers([], {
      "POST /api/v1/workflows/wf1/triggers": () =>
        problemResponse(
          422,
          "invalid_trigger_config",
          "The trigger config is invalid",
          {
            errors: [
              {
                path: "config/expression",
                code: "cron_interval_too_short",
                message: "The schedule fires more often than every 60 seconds",
              },
            ],
          },
        ),
    });
    const user = userEvent.setup();
    renderCards();
    await openAddMenu(user);
    await user.click(await screen.findByRole("button", { name: /Schedule/ }));
    const dialog = await screen.findByRole("dialog");
    const cron = within(dialog).getByLabelText("Cron expression");

    await user.clear(cron);
    await user.type(cron, "61 * * * *");
    expect(
      within(dialog).getByText(/minute field is out of range/),
    ).toBeTruthy();

    await user.clear(cron);
    await user.type(cron, "* * * * *");
    await user.click(
      within(dialog).getByRole("button", { name: "Create schedule" }),
    );
    expect(
      await within(dialog).findByText(
        "The schedule fires more often than every 60 seconds",
      ),
    ).toBeTruthy();
    // The dialog stays open so the user can fix it.
    expect(screen.getByRole("dialog")).toBeTruthy();
  });

  it("creates a polling Trigger that reads an IMAP mailbox with an imap credential", async () => {
    stubFetch({});
    const calls = stubTriggers([], {
      "GET /api/v1/credentials": () =>
        jsonResponse(200, {
          items: [
            {
              id: "00000000-0000-4000-8000-0000000000c1",
              name: "Gmail",
              kind: "imap",
              created_at: "2026-01-01T00:00:00Z",
              updated_at: "2026-01-01T00:00:00Z",
            },
          ],
          next_cursor: null,
        }),
    });
    const user = userEvent.setup();
    renderCards();
    await openAddMenu(user);
    await user.click(await screen.findByRole("button", { name: /Polling/ }));

    const dialog = await screen.findByRole("dialog");
    await user.selectOptions(
      within(dialog).getByLabelText("Source"),
      "IMAP mailbox (email)",
    );
    expect(
      within(dialog).getByText(/imap\.gmail\.com, port 993, SSL/),
    ).toBeTruthy();
    await user.selectOptions(
      within(dialog).getByLabelText("Credential"),
      "00000000-0000-4000-8000-0000000000c1",
    );
    await user.selectOptions(
      within(dialog).getByLabelText("Messages"),
      "Subject contains",
    );
    await user.type(within(dialog).getByLabelText("Subject text"), "Invoice");
    await user.click(
      within(dialog).getByRole("button", { name: "Create polling trigger" }),
    );

    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST")?.body).toEqual({
        kind: "poll",
        config: {
          source: "imap",
          credential_id: "00000000-0000-4000-8000-0000000000c1",
          mailbox: "INBOX",
          search: "SUBJECT Invoice",
          interval_s: 300,
        },
      }),
    );
  });

  it("creates a polling Trigger from the request and the item identity field", async () => {
    stubFetch({});
    const calls = stubTriggers([], {
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items: [], next_cursor: null }),
    });
    const user = userEvent.setup();
    renderCards();
    await openAddMenu(user);
    await user.click(await screen.findByRole("button", { name: /Polling/ }));

    const dialog = await screen.findByRole("dialog");
    await user.type(
      within(dialog).getByLabelText("URL"),
      "https://api.example.com/items",
    );
    const items = within(dialog).getByLabelText("Items in the response");
    await user.clear(items);
    await user.type(items, "data");
    const identity = within(dialog).getByLabelText("Item identity field");
    await user.clear(identity);
    await user.type(identity, "uuid");
    await user.click(
      within(dialog).getByRole("button", { name: "Create polling trigger" }),
    );

    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST")?.body).toEqual({
        kind: "poll",
        config: {
          request: {
            method: "GET",
            url: "https://api.example.com/items",
            headers: {},
            query: {},
          },
          items: "data",
          dedupe_key: "uuid",
          interval_s: 300,
        },
      }),
    );
  });

  it("deletes a Trigger only after confirmation", async () => {
    const calls = stubTriggers([trigger({ id: "t1" })], {
      "DELETE /api/v1/triggers/t1": () => new Response(null, { status: 204 }),
    });
    const user = userEvent.setup();
    renderCards();
    await user.click(
      await screen.findByRole(
        "button",
        { name: "Edit Webhook trigger" },
        { timeout: 3000 },
      ),
    );
    const dialog = await screen.findByRole("dialog");

    await user.click(within(dialog).getByRole("button", { name: "Delete" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(
      within(dialog).getByRole("button", { name: "Yes, delete" }),
    );

    await waitFor(() =>
      expect(calls.some((c) => c.method === "DELETE")).toBe(true),
    );
  });
});

describe("the manual card", () => {
  it("explains when the Workflow has no published Version, and does not run", async () => {
    const calls = stubTriggers([]);
    const user = userEvent.setup();
    renderCards(false);
    await user.click(
      await screen.findByRole("button", { name: "Run" }, { timeout: 3000 }),
    );

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText(/no published version yet/)).toBeTruthy();
    expect(
      (within(dialog).getByRole("button", { name: "Run" }) as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("starts a manual Run with the payload and links to it", async () => {
    const calls = stubTriggers([], {
      "POST /api/v1/workflows/wf1/runs": () =>
        jsonResponse(201, { id: "run-9", status: "queued" }),
    });
    const user = userEvent.setup();
    renderCards(true);
    await user.click(
      await screen.findByRole("button", { name: "Run" }, { timeout: 3000 }),
    );
    const dialog = await screen.findByRole("dialog");

    const payload = within(dialog).getByLabelText("Payload (JSON)");
    await user.clear(payload);
    await user.type(payload, '{{"name": "Ada"}');
    await user.click(within(dialog).getByRole("button", { name: "Run" }));

    const link = await within(dialog).findByRole("link", {
      name: /Open the run/,
    });
    expect(link.getAttribute("href")).toBe("/runs/run-9");
    expect(
      calls.find((c) => c.method === "POST" && c.url.includes("/runs"))?.body,
    ).toEqual({
      payload: { name: "Ada" },
    });
  });

  it("refuses a payload that is not a JSON object", async () => {
    stubTriggers([]);
    const user = userEvent.setup();
    renderCards(true);
    await user.click(
      await screen.findByRole("button", { name: "Run" }, { timeout: 3000 }),
    );
    const dialog = await screen.findByRole("dialog");
    const payload = within(dialog).getByLabelText("Payload (JSON)");
    await user.clear(payload);
    await user.type(payload, "{{oops");
    await user.click(within(dialog).getByRole("button", { name: "Run" }));
    expect(
      await within(dialog).findByText("The payload is not valid JSON."),
    ).toBeTruthy();

    await user.clear(payload);
    await user.type(payload, "[[1]");
    await user.click(within(dialog).getByRole("button", { name: "Run" }));
    expect(
      await within(dialog).findByText(/must be a JSON object/),
    ).toBeTruthy();
  });
});
