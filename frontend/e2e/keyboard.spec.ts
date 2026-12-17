import { expect, type Page, test } from "@playwright/test";
import { closePanel, tile } from "./support/editor";

// Keyboard only: a Workflow is created and a Step added without the mouse. Each control is
// reached by Tab, so the focus order and the focus rings are what a keyboard user meets.
async function tabTo(page: Page, name: string, limit = 80): Promise<void> {
  const target = page.getByRole("button", { name, exact: true });
  for (let presses = 0; presses < limit; presses++) {
    if (await target.evaluate((node) => node === document.activeElement))
      return;
    await page.keyboard.press("Tab");
  }
  throw new Error(`could not reach "${name}" with Tab`);
}

test("a Workflow is created and a Step added with the keyboard alone", async ({
  page,
}) => {
  await page.goto("/workflows");
  await tabTo(page, "New workflow");
  await expect(
    page.getByRole("button", { name: "New workflow" }),
  ).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/workflows\/[^/]+\/edit$/);

  await tabTo(page, "Add first step");
  await page.keyboard.press("Enter");
  const drawer = page.getByRole("dialog", { name: "Add a step" });
  await expect(drawer).toBeVisible();
  // The search box takes focus when the picker opens; typing and Enter choose the first match.
  await expect(drawer.getByRole("combobox")).toBeFocused();
  await page.keyboard.type("Delay");
  await page.keyboard.press("Enter");
  await expect(drawer).toBeHidden();
  await expect(tile(page, "delay_1")).toBeVisible();
});

test("a Node opens in the panel from the keyboard and the panel closes with Escape", async ({
  page,
}) => {
  await page.goto("/workflows");
  await page.getByRole("button", { name: "New workflow" }).click();
  await expect(page).toHaveURL(/\/workflows\/[^/]+\/edit$/);
  await page.getByRole("button", { name: "Add first step" }).click();
  await page
    .getByRole("dialog", { name: "Add a step" })
    .getByRole("combobox")
    .fill("Delay");
  await page.keyboard.press("Enter");
  await expect(tile(page, "delay_1")).toBeVisible();

  // Focus the Node itself (React Flow makes each node focusable) and open it with Enter.
  const node = page.locator('.react-flow__node[data-id="delay_1"]');
  await node.focus();
  await expect(node).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("textbox", { name: "Node name" })).toBeVisible();
  await closePanel(page);
});
