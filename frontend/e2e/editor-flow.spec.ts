import { expect, test } from "@playwright/test";
import {
  closePanel,
  fillField,
  newWorkflow,
  openNode,
  pickNode,
  tile,
} from "./support/editor";

// The main flow against the composed app (the API serves the built SPA on one origin, with no
// login): a Workflow is built from an empty canvas, wired with an error path and a skipped
// branch, configured in the panel, and test-run. The canvas must show each Step's status.
//
//   Trigger (webhook) -> http_1 -> condition_1 --true--> transform_1 -> delay_1
//                          |
//                          +--error--> delay_2   (skipped: the HTTP call succeeds)
//                                      condition_1 --false--> (nothing; the false port is open)
const HEALTH_URL = "http://localhost:8771/api/v1/health";

test("a Workflow is built from an empty canvas and its Test Run is shown on the canvas", async ({
  page,
}) => {
  const name = `Editor flow ${Date.now()}`;
  await newWorkflow(page, name);

  // A webhook Trigger from the Trigger card, which sits left of the Root Nodes.
  await page.getByRole("button", { name: "Add trigger" }).click();
  await page
    .getByRole("list", { name: "Trigger kinds" })
    .getByRole("button", { name: /^Webhook/ })
    .click();
  const dialog = page.getByRole("dialog");
  await dialog.getByRole("button", { name: "Create webhook" }).click();
  await expect(page.getByRole("textbox", { name: "Webhook URL" })).toHaveValue(
    /\/hooks\//,
  );
  await page.keyboard.press("Escape");
  await expect(dialog).toBeHidden();

  // The minimap sits over the bottom-right corner, where nodes land: close it so the tiles are
  // clickable (the same control a user presses).
  const minimap = page.getByRole("button", { name: "Minimap" });
  if ((await minimap.getAttribute("aria-pressed")) === "true")
    await minimap.click();

  // The first Node, from the "Add first step" control on the empty canvas.
  await page.getByRole("button", { name: "Add first step" }).click();
  await pickNode(page, "HTTP");
  await expect(tile(page, "http_1")).toBeVisible();

  await openNode(page, "http_1");
  await fillField(page, "url", HEALTH_URL);
  await closePanel(page);

  // A Condition from the "+" on the HTTP Node's output port.
  await page.getByRole("button", { name: "Add a step after http_1" }).click();
  await pickNode(page, "Condition");
  await expect(tile(page, "condition_1")).toBeVisible();
  await openNode(page, "condition_1");
  await fillField(page, "expression", "steps.http_1.output.status = 200");
  await closePanel(page);

  // A Delay from the "+" on the Condition's true port.
  await page
    .getByRole("button", { name: "Add a step after condition_1 on true" })
    .click();
  await pickNode(page, "Delay");
  await expect(tile(page, "delay_1")).toBeVisible();
  await openNode(page, "delay_1");
  await fillField(page, "duration_s", "1");
  await closePanel(page);

  // A Transform inserted on the Edge between the Condition and the Delay.
  await page
    .getByRole("button", {
      name: "Insert a step between condition_1 and delay_1",
    })
    .click({ force: true });
  await pickNode(page, "Transform");
  await expect(tile(page, "transform_1")).toBeVisible();
  await openNode(page, "transform_1");
  await fillField(page, "expression", '{"shaped": true}');
  await closePanel(page);

  // The error path: a Delay from the HTTP Node's error port.
  await tile(page, "http_1").hover();
  await page
    .locator(
      '[data-node-key="http_1"] button[aria-label="Add an error path after http_1"]',
    )
    .last()
    .click({ force: true });
  await pickNode(page, "Delay");
  await expect(tile(page, "delay_2")).toBeVisible();
  await openNode(page, "delay_2");
  await fillField(page, "duration_s", "1");
  await closePanel(page);

  await page
    .getByRole("button", { name: "Test workflow", exact: true })
    .click();
  // Starting a Test Run leaves the panel closed (the selected Node does not open).
  await expect(page.getByRole("textbox", { name: "Node name" })).toBeHidden({
    timeout: 2000,
  });

  // Playback: the Steps that ran are succeeded, the error path is skipped.
  await expect(tile(page, "http_1")).toHaveAttribute(
    "data-status",
    "succeeded",
    {
      timeout: 30_000,
    },
  );
  await expect(tile(page, "condition_1")).toHaveAttribute(
    "data-status",
    "succeeded",
  );
  await expect(tile(page, "transform_1")).toHaveAttribute(
    "data-status",
    "succeeded",
  );
  await expect(tile(page, "delay_1")).toHaveAttribute(
    "data-status",
    "succeeded",
    {
      timeout: 30_000,
    },
  );
  await expect(tile(page, "delay_2")).toHaveAttribute("data-status", "skipped");
  await expect(page.locator(".aw-edge--skipped").first()).toBeAttached();
  await expect(page.getByRole("textbox", { name: "Node name" })).toBeHidden({
    timeout: 2000,
  });

  // A finished Node shows its Step data: its Output names the health answer.
  await tile(page, "http_1").click();
  await expect(page.getByRole("textbox", { name: "Node name" })).toHaveValue(
    "http_1",
  );
  const output = page.getByRole("region", { name: "Output" });
  await expect(output).toContainText("200");
  await expect(output).toContainText("status");
});
