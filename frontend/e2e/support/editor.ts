import { expect, type Page } from "@playwright/test";

/** Opens the dashboard and creates an empty Workflow named `name`; returns on the editor. */
export async function newWorkflow(page: Page, name: string): Promise<void> {
  await page.goto("/");
  await expect(page).toHaveURL(/\/workflows$/);
  await page.getByRole("button", { name: "New workflow" }).click();
  await expect(page).toHaveURL(/\/workflows\/[^/]+\/edit$/);
  // The name is a button in the top bar; clicking it opens the rename field.
  await page.getByTitle("Rename workflow").click();
  const title = page.getByLabel("Workflow name");
  await title.fill(name);
  await title.press("Enter");
  await expect(page.getByTitle("Rename workflow")).toHaveText(name);
}

/** Picks a Node type in the "Add a step" drawer (the search box narrows the list). */
export async function pickNode(page: Page, type: string): Promise<void> {
  const drawer = page.getByRole("dialog", { name: "Add a step" });
  await expect(drawer).toBeVisible();
  await drawer.getByRole("combobox").fill(type);
  await drawer
    .getByRole("option", { name: new RegExp(`^${type}\\b`) })
    .first()
    .click();
  await expect(drawer).toBeHidden();
}

/** The React Flow tile of a Node by its key (`http_1`, `delay_2`, ...). */
export function tile(page: Page, key: string) {
  return page.locator(`[data-node-key="${key}"]`);
}

/** Opens a Node in the slide-over panel. A double-click is how the editor opens a Node. */
export async function openNode(page: Page, key: string): Promise<void> {
  await tile(page, key).dblclick();
  await expect(page.getByRole("textbox", { name: "Node name" })).toBeVisible();
}

/** Fills a Node's config field by its schema name (RJSF renders it as `#root_<name>`). */
export async function fillField(
  page: Page,
  name: string,
  value: string,
): Promise<void> {
  const field = page.locator(`#root_${name}`);
  await field.fill(value);
  await field.blur();
}

/** Closes the slide-over panel with Escape and waits until it is gone. */
export async function closePanel(page: Page): Promise<void> {
  await page.keyboard.press("Escape");
  await expect(page.getByRole("textbox", { name: "Node name" })).toBeHidden();
}
