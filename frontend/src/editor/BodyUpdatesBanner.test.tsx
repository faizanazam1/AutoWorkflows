import { QueryClientProvider } from "@tanstack/react-query";
import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { createQueryClient } from "../api/queryClient";
import { jsonResponse, stubFetch } from "../test/fetchStub";
import { BodyUpdatesBanner } from "./BodyUpdatesBanner";

function renderBanner() {
  render(
    <QueryClientProvider client={createQueryClient()}>
      <BodyUpdatesBanner workflowId="wf1" />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("Body Workflow banner", () => {
  it("names each Body Workflow whose active version is newer than the pinned one", async () => {
    stubFetch({
      "GET /api/v1/workflows/wf1/body-updates": () =>
        jsonResponse(200, [
          {
            workflow_id: "b1",
            name: "Enrich customer",
            pinned_version_no: 1,
            active_version_no: 3,
          },
          {
            workflow_id: "b2",
            name: "Send receipt",
            pinned_version_no: 4,
            active_version_no: 2,
          },
        ]),
    });
    renderBanner();

    const banner = await screen.findByRole("status");
    expect(banner.textContent).toContain("Enrich customer");
    expect(banner.textContent).toContain("version 3");
    expect(banner.textContent).toMatch(/publish/i);
    // A Body rolled back to an older version is not a newer one, so it is not named.
    expect(banner.textContent).not.toContain("Send receipt");
  });

  it("is hidden when no referenced Body Workflow has moved on", async () => {
    stubFetch({
      "GET /api/v1/workflows/wf1/body-updates": () => jsonResponse(200, []),
    });
    renderBanner();

    // Let the query answer; the banner then renders nothing.
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    expect(screen.queryByRole("status")).toBeNull();
  });
});
