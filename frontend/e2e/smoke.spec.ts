import { expect, test } from "@playwright/test";

// The MVP flow for a recruiter (spec "Demo and onboarding", Seam D): no account, a sample
// Workflow, a Test Run, and the run's timeline reaching "succeeded" live.
test("a guest opens a sample Workflow and watches its Test Run finish", async ({
  page,
}) => {
  await page.goto("/login");
  await page.getByRole("button", { name: "Try the demo" }).click();
  await expect(page).toHaveURL(/\/workflows$/);

  // "Slow and steady" has a three-second Delay, so the timeline has time to move.
  await page.getByRole("link", { name: "Edit Slow and steady" }).click();
  await expect(page).toHaveURL(/\/workflows\/[^/]+\/edit$/);

  await page.getByRole("button", { name: "Test run", exact: true }).click();
  await expect(page.getByText(/^Test run succeeded/)).toBeVisible({
    timeout: 30_000,
  });

  await page.getByRole("link", { name: "Open run" }).click();
  await expect(page).toHaveURL(/\/runs\/[^/]+$/);
  await expect(page.locator(".run-status")).toHaveText("succeeded", {
    timeout: 30_000,
  });
  await expect(page.getByRole("list", { name: "Timeline" })).toContainText(
    "Run succeeded",
  );
});
