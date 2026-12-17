import { mkdirSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";

// The visual QA pass (ticket 08). Not part of the default run: it seeds nothing itself, it
// screenshots the data the API already holds (starters, Test Runs, a failing Run and a pending
// Approval are created with the API first). Run with:
//   VISUAL_QA=1 SMOKE_BASE_URL=... npx playwright test e2e/visual-qa.spec.ts
// Screenshots land in SCREENSHOT_DIR (default: the repository's screenshots/08 folder).

const enabled = process.env.VISUAL_QA === "1";
const outDir =
  process.env.SCREENSHOT_DIR ??
  fileURLToPath(
    new URL("../../.scratch/editor-redesign/screenshots/08", import.meta.url),
  );
const HEADERS = { "X-Requested-With": "x" };

type Theme = "dark" | "light";
const THEMES: Theme[] = ["dark", "light"];
const WIDTHS = [1440, 1920];

interface Found {
  id: string;
  name: string;
}

async function workflowNamed(page: Page, name: string): Promise<Found> {
  const list = await page.request.get("/api/v1/workflows?limit=200");
  const items = ((await list.json()) as { items: Array<Found> }).items;
  const found = items.find((item) => item.name === name);
  if (!found) throw new Error(`no workflow named ${name}`);
  return found;
}

async function latestRunId(
  page: Page,
  workflowId: string,
  status: string,
): Promise<string> {
  const list = await page.request.get(`/api/v1/workflows/${workflowId}/runs`);
  const items = (
    (await list.json()) as { items: Array<{ id: string; status: string }> }
  ).items;
  const found = items.find((item) => item.status === status);
  if (!found) throw new Error(`no ${status} run for ${workflowId}`);
  return found.id;
}

test.describe("visual QA", () => {
  test.skip(!enabled, "set VISUAL_QA=1 to take the screenshots");
  test.describe.configure({ mode: "serial" });

  let hello: Found;
  let router: Found;
  let failing: Found;
  let approval: Found;
  let succeededRun: string;
  let failedRun: string;
  let runningRun: string;

  test.beforeAll(async ({ browser }) => {
    mkdirSync(outDir, { recursive: true });
    const context = await browser.newContext({
      baseURL: process.env.SMOKE_BASE_URL,
    });
    const page = await context.newPage();
    hello = await workflowNamed(page, "Hello, world");
    router = await workflowNamed(page, "Order router");
    failing = await workflowNamed(page, "Nightly export (failing)");
    approval = await workflowNamed(page, "Refund approval");
    // A published Version, so the Versions page has something to show.
    await page.request.post(`/api/v1/workflows/${hello.id}/publish`, {
      headers: HEADERS,
      data: {},
    });
    succeededRun = await latestRunId(page, router.id, "succeeded");
    failedRun = await latestRunId(page, failing.id, "failed");
    runningRun = await latestRunId(page, approval.id, "running");
    await context.close();
  });

  for (const theme of THEMES) {
    for (const width of WIDTHS) {
      test.describe(`${theme} ${width}px`, () => {
        test.use({ viewport: { width, height: 900 } });

        test.beforeEach(async ({ page }) => {
          await page.addInitScript((choice) => {
            window.localStorage.setItem("aw-theme", choice);
          }, theme);
        });

        const shot = async (page: Page, name: string) => {
          await page.waitForLoadState("networkidle");
          await page.screenshot({
            path: join(outDir, `${name}-${theme}-${width}.png`),
            fullPage: false,
          });
        };

        test("dashboard", async ({ page }) => {
          await page.goto("/workflows");
          await expect(
            page.getByRole("link", { name: /Workflows/ }).first(),
          ).toBeVisible();
          await shot(page, "dashboard");
        });

        test("editor: hello", async ({ page }) => {
          await page.goto(`/workflows/${hello.id}/edit`);
          await expect(page.locator("[data-node-key]").first()).toBeVisible();
          await shot(page, "editor-hello");
        });

        test("editor: router", async ({ page }) => {
          await page.goto(`/workflows/${router.id}/edit`);
          await expect(page.locator("[data-node-key]").first()).toBeVisible();
          await shot(page, "editor-router");
        });

        test("editor: router with a succeeded run", async ({ page }) => {
          await page.goto(`/workflows/${router.id}/edit?run=${succeededRun}`);
          await expect(
            page.locator('[data-status="succeeded"]').first(),
          ).toBeVisible({ timeout: 20_000 });
          await shot(page, "editor-run-succeeded");
        });

        test("editor: failing run", async ({ page }) => {
          await page.goto(`/workflows/${failing.id}/edit?run=${failedRun}`);
          await expect(
            page.locator('[data-status="failed"]').first(),
          ).toBeVisible({ timeout: 20_000 });
          await shot(page, "editor-run-failed");
        });

        test("editor: pending approval", async ({ page }) => {
          await page.goto(`/workflows/${approval.id}/edit?run=${runningRun}`);
          await expect(
            page
              .locator('[data-status="waiting"], [data-status="running"]')
              .first(),
          ).toBeVisible({
            timeout: 20_000,
          });
          await shot(page, "editor-run-waiting");
        });

        test("editor: add-a-step picker", async ({ page }) => {
          await page.goto(`/workflows/${router.id}/edit`);
          await expect(page.locator("[data-node-key]").first()).toBeVisible();
          await page
            .getByRole("button", { name: "Add a step", exact: true })
            .click();
          await expect(
            page.getByRole("dialog", { name: "Add a step" }),
          ).toBeVisible();
          await shot(page, "editor-picker");
          await page.keyboard.press("Escape");
        });

        test("editor: node panel", async ({ page }) => {
          await page.goto(`/workflows/${router.id}/edit`);
          const first = page.locator("[data-node-key]").first();
          await expect(first).toBeVisible();
          await first.dblclick();
          await expect(
            page.getByRole("textbox", { name: "Node name" }),
          ).toBeVisible();
          await shot(page, "editor-panel");
        });

        test("versions", async ({ page }) => {
          await page.goto(`/workflows/${hello.id}/versions`);
          await shot(page, "versions");
        });

        test("runs", async ({ page }) => {
          await page.goto("/runs");
          await shot(page, "runs");
        });

        test("run detail", async ({ page }) => {
          await page.goto(`/runs/${succeededRun}`);
          await shot(page, "run-detail");
        });

        test("approvals", async ({ page }) => {
          await page.goto("/approvals");
          await shot(page, "approvals");
        });

        test("failed runs", async ({ page }) => {
          await page.goto("/failed-runs");
          await shot(page, "failed-runs");
        });

        test("credentials", async ({ page }) => {
          await page.goto("/credentials");
          await shot(page, "credentials");
        });

        test("settings", async ({ page }) => {
          await page.goto("/settings");
          await shot(page, "settings");
        });

        test("not found", async ({ page }) => {
          await page.goto("/no-such-page");
          await shot(page, "not-found");
        });
      });
    }
  }
});
