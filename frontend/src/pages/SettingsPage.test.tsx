import { QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../api/queryClient";
import { TooltipProvider } from "../components/ui/tooltip";
import {
  type FetchCall,
  jsonResponse,
  problemResponse,
  stubFetch,
} from "../test/fetchStub";
import { SettingsPage } from "./SettingsPage";

const WORKFLOWS = {
  items: [
    {
      id: "w1",
      name: "Draft only",
      archived_at: null,
      active_version_id: null,
    },
    {
      id: "w2",
      name: "Notify on failure",
      archived_at: null,
      active_version_id: "v1",
    },
  ],
  next_cursor: null,
};

function renderPage() {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <MemoryRouter>
        <TooltipProvider>
          <SettingsPage />
        </TooltipProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

function stubSettings(errorWorkflow: string | null = null, refuse = "") {
  let current = errorWorkflow;
  const calls = stubFetch({
    "GET /api/v1/workspace": () =>
      jsonResponse(200, {
        id: "ws",
        name: "Local",
        settings: { error_workflow_id: current },
      }),
    "PATCH /api/v1/workspace": (call: FetchCall) => {
      const body = call.body as {
        settings: { error_workflow_id: string | null };
      };
      if (body.settings.error_workflow_id === refuse) {
        return problemResponse(
          422,
          "error_workflow_invalid",
          "The error workflow must be a published workflow",
        );
      }
      current = body.settings.error_workflow_id;
      return jsonResponse(200, {
        id: "ws",
        name: "Local",
        settings: { error_workflow_id: current },
      });
    },
    "GET /api/v1/workflows": () => jsonResponse(200, WORKFLOWS),
    "GET /api/v1/system": () =>
      jsonResponse(200, {
        version: "0.9.1",
        role: "all",
        health: { status: "ok", app: "ok", database: "ok" },
      }),
  });
  return calls;
}

describe("the Settings page", () => {
  it("saves the Error workflow, offering only published workflows", async () => {
    const calls = stubSettings();
    const user = userEvent.setup();
    renderPage();

    const picker = await screen.findByLabelText("Workflow");
    await screen.findByRole("option", { name: "Notify on failure" });
    expect(screen.queryByRole("option", { name: "Draft only" })).toBeNull();

    await user.selectOptions(picker, "w2");

    await waitFor(() =>
      expect(calls.find((call) => call.method === "PATCH")?.body).toEqual({
        settings: { error_workflow_id: "w2" },
      }),
    );
    await waitFor(() => expect((picker as HTMLSelectElement).value).toBe("w2"));
  });

  it("clears the Error workflow with None", async () => {
    const calls = stubSettings("w2");
    const user = userEvent.setup();
    renderPage();

    const picker = await screen.findByLabelText("Workflow");
    await waitFor(() => expect((picker as HTMLSelectElement).value).toBe("w2"));
    await user.selectOptions(picker, "");

    await waitFor(() =>
      expect(calls.find((call) => call.method === "PATCH")?.body).toEqual({
        settings: { error_workflow_id: null },
      }),
    );
  });

  it("shows the server's message when the choice is refused", async () => {
    stubSettings(null, "w2");
    const user = userEvent.setup();
    renderPage();
    const picker = await screen.findByLabelText("Workflow");
    await screen.findByRole("option", { name: "Notify on failure" });

    await user.selectOptions(picker, "w2");

    expect((await screen.findByRole("alert")).textContent).toContain(
      "must be a published workflow",
    );
  });

  it("shows the version and health in the About box, retention as read-only, and the theme choice", async () => {
    stubSettings();
    renderPage();

    expect(await screen.findByText("0.9.1")).toBeTruthy();
    expect(screen.getByText("Healthy")).toBeTruthy();
    expect(screen.getByText("Connected")).toBeTruthy();
    expect(screen.getByText("Read-only")).toBeTruthy();
  });

  it("changes the theme and remembers it", async () => {
    stubSettings();
    const user = userEvent.setup();
    renderPage();

    await user.click(await screen.findByRole("button", { name: "Light" }));

    expect(localStorage.getItem("aw-theme")).toBe("light");
    expect(
      screen
        .getByRole("button", { name: "Light" })
        .getAttribute("aria-pressed"),
    ).toBe("true");
  });
});
