import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../api/queryClient";
import {
  type FetchCall,
  jsonResponse,
  problemResponse,
  stubFetch,
} from "../test/fetchStub";
import { CredentialsPage } from "./CredentialsPage";

const KINDS = [
  {
    kind: "bearer",
    label: "Bearer",
    fields: [
      {
        name: "token",
        label: "Token",
        secret: true,
        required: true,
        type: "string",
        choices: [],
      },
    ],
  },
  {
    kind: "smtp",
    label: "SMTP",
    fields: [
      {
        name: "host",
        label: "Host",
        secret: false,
        required: true,
        type: "string",
        choices: [],
      },
      {
        name: "port",
        label: "Port",
        secret: false,
        required: true,
        type: "integer",
        choices: [],
      },
      {
        name: "username",
        label: "Username",
        secret: false,
        required: false,
        type: "string",
        choices: [],
      },
      {
        name: "password",
        label: "Password",
        secret: true,
        required: true,
        type: "string",
        choices: [],
      },
    ],
  },
];

const EXISTING = {
  id: "c1",
  name: "Team token",
  kind: "bearer",
  display_value: null,
  created_at: "2026-12-01T10:00:00Z",
  updated_at: "2026-12-02T10:00:00Z",
};

function renderPage() {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <CredentialsPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

function stub(extra: Record<string, (call: FetchCall) => Response> = {}) {
  let items = [EXISTING];
  return stubFetch({
    "GET /api/v1/credentials": () =>
      jsonResponse(200, { items, next_cursor: null }),
    "GET /api/v1/credential-kinds": () => jsonResponse(200, KINDS),
    "POST /api/v1/credentials": (call) => {
      const body = call.body as { name: string; kind: string };
      const created = {
        ...EXISTING,
        id: "c2",
        name: body.name,
        kind: body.kind,
      };
      items = [created, ...items];
      return jsonResponse(201, created);
    },
    ...extra,
  });
}

describe("the Credentials page", () => {
  it("lists credentials with name, kind and last updated, and never a secret", async () => {
    stub();
    renderPage();

    const table = await screen.findByRole("table", { name: "Credentials" });
    expect(within(table).getByText("Team token")).toBeTruthy();
    expect(within(table).getByText("Bearer")).toBeTruthy();
    expect(within(table).getByText("Saved, hidden")).toBeTruthy();
    expect(table.textContent).not.toMatch(/secret value/i);
  });

  it("generates the form from the kind, so SMTP needs no special code", async () => {
    const calls = stub();
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole("table", { name: "Credentials" });

    await user.click(screen.getByRole("button", { name: "New credential" }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText("Name"), "Local mail");
    await user.selectOptions(within(dialog).getByLabelText("Kind"), "smtp");
    await user.type(within(dialog).getByLabelText("Host"), "localhost");
    await user.type(within(dialog).getByLabelText("Port"), "1025");
    const password = within(dialog).getByLabelText("Password");
    expect(password.getAttribute("type")).toBe("password");
    await user.type(password, "hunter2!");
    await user.click(within(dialog).getByRole("button", { name: "Create" }));

    await waitFor(() =>
      expect(calls.find((call) => call.method === "POST")?.body).toEqual({
        name: "Local mail",
        kind: "smtp",
        secret: { host: "localhost", port: 1025, password: "hunter2!" },
      }),
    );
    expect(await screen.findByText("Local mail")).toBeTruthy();
  });

  it("shows a saved secret as set and replaces it only on request, never revealing it", async () => {
    const calls = stub({
      "PUT /api/v1/credentials/c1": () =>
        jsonResponse(200, { ...EXISTING, name: "Team token" }),
    });
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "Edit Team token" }),
    );

    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByText("Set")).toBeTruthy();
    expect(within(dialog).queryByLabelText("Token")).toBeNull();

    await user.click(
      within(dialog).getByRole("button", { name: "Replace secret" }),
    );
    await user.type(within(dialog).getByLabelText("Token"), "new-token-value");
    await user.click(within(dialog).getByRole("button", { name: "Save" }));

    await waitFor(() =>
      expect(calls.find((call) => call.method === "PUT")?.body).toEqual({
        name: "Team token",
        secret: { token: "new-token-value" },
      }),
    );
  });

  it("shows what uses a credential before deleting it, then deletes with confirmation", async () => {
    const calls = stub({
      "GET /api/v1/credentials/c1": () =>
        jsonResponse(200, {
          ...EXISTING,
          used_by: [{ workflow_id: "w1", name: "Nightly sync" }],
        }),
      "DELETE /api/v1/credentials/c1": () =>
        new Response(null, { status: 204 }),
    });
    const user = userEvent.setup();
    renderPage();
    await user.click(
      await screen.findByRole("button", { name: "Delete Team token" }),
    );

    const dialog = await screen.findByRole("dialog");
    const usedBy = within(dialog).getByRole("list", { name: "Used by" });
    expect(within(usedBy).getByText("Nightly sync")).toBeTruthy();

    await user.click(
      within(dialog).getByRole("button", { name: "Delete credential" }),
    );
    await waitFor(() => {
      const call = calls.find((c) => c.method === "DELETE");
      expect(call?.url).toContain("confirm=true");
    });
  });

  it("shows the server's message when a secret is refused", async () => {
    stub({
      "POST /api/v1/credentials": () =>
        problemResponse(422, "secret_invalid", "The credential is not valid", {
          errors: [
            {
              path: "/secret/token",
              code: "secret_invalid",
              message: "/secret/token is not valid for kind 'bearer'",
            },
          ],
        }),
    });
    const user = userEvent.setup();
    renderPage();
    await screen.findByRole("table", { name: "Credentials" });
    await user.click(screen.getByRole("button", { name: "New credential" }));
    const dialog = await screen.findByRole("dialog");
    await user.type(within(dialog).getByLabelText("Name"), "Bad");
    await user.type(within(dialog).getByLabelText("Token"), "x");
    await user.click(within(dialog).getByRole("button", { name: "Create" }));

    expect(
      (await within(dialog).findAllByRole("alert")).some((a) =>
        a.textContent?.includes("not valid for kind"),
      ),
    ).toBe(true);
  });
});

describe("the non-secret detail under a Credential's name", () => {
  const SERVICE_ACCOUNT = {
    id: "c3",
    name: "Sheets bot",
    kind: "google_service_account",
    display_value: "bot@demo.iam.gserviceaccount.com",
    created_at: "2026-12-01T10:00:00Z",
    updated_at: "2026-12-02T10:00:00Z",
  };

  it("shows a Google service account's email as the sheets to share with", async () => {
    stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, {
          items: [SERVICE_ACCOUNT, EXISTING],
          next_cursor: null,
        }),
      "GET /api/v1/credential-kinds": () => jsonResponse(200, KINDS),
    });
    renderPage();

    const table = await screen.findByRole("table", { name: "Credentials" });
    expect(
      within(table).getByText(
        "Share sheets with bot@demo.iam.gserviceaccount.com",
      ),
    ).toBeTruthy();
  });

  it("shows nothing extra for a Credential with no display value", async () => {
    stubFetch({
      "GET /api/v1/credentials": () =>
        jsonResponse(200, { items: [EXISTING], next_cursor: null }),
      "GET /api/v1/credential-kinds": () => jsonResponse(200, KINDS),
    });
    renderPage();

    const row = (await screen.findByText("Team token")).closest("tr");
    expect(row?.textContent).not.toMatch(/Share sheets/);
    expect(within(row as HTMLElement).getByText("Saved, hidden")).toBeTruthy();
    // The name cell holds only the name: no detail line under it.
    const nameCell = row?.querySelector("td");
    expect(nameCell?.children.length).toBe(1);
  });
});
