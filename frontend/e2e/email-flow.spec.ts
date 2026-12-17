import { expect, test } from "@playwright/test";
import {
  fillField,
  newWorkflow,
  openNode,
  pickNode,
  tile,
} from "./support/editor";
import { CATCHER_PORT, SmtpCatcher } from "./support/smtpCatcher";

// The mail flow: an `smtp` Credential is created through the Credentials page against the local
// catcher (a scripted SMTP server standing in for Mailpit), an Email Node sends a message in a
// Test Run, and the catcher must have received it.
test.describe.configure({ mode: "serial" });

const catcher = new SmtpCatcher();

// The app under test may run in a container (CI's `docker compose`), which cannot reach a catcher
// on the host's 127.0.0.1. The flow runs against a locally started app; CI skips it.
const skipReason =
  "the app runs in a container that cannot reach the host's catcher";

test.beforeAll(async () => {
  if (process.env.CI) return;
  await catcher.start();
});

test.afterAll(() => {
  catcher.stop();
});

test("an smtp Credential sends an Email Node's message in a Test Run", async ({
  page,
}) => {
  test.skip(!!process.env.CI, skipReason);
  const stamp = Date.now();
  const credentialName = `Local catcher ${stamp}`;
  const subject = `Hello from the editor ${stamp}`;

  // The Credential, from the real Credentials form (its kinds come from /credential-kinds).
  await page.goto("/credentials");
  await page.getByRole("button", { name: "New credential" }).first().click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Name").fill(credentialName);
  await dialog.getByLabel("Kind").selectOption("smtp");
  await dialog.getByLabel("Host", { exact: true }).fill("127.0.0.1");
  await dialog.getByLabel("Port", { exact: true }).fill(String(CATCHER_PORT));
  await dialog.getByLabel("Security").selectOption("none");
  await dialog.getByRole("button", { name: "Create", exact: true }).click();
  await expect(dialog).toBeHidden();
  await expect(page.getByRole("table", { name: "Credentials" })).toContainText(
    credentialName,
  );

  // An Email Node in a new Workflow, configured in the panel with that Credential.
  await newWorkflow(page, `Mail flow ${stamp}`);
  await page.getByRole("button", { name: "Add first step" }).click();
  await pickNode(page, "Email");
  await expect(tile(page, "email_1")).toBeVisible();
  await openNode(page, "email_1");
  await fillField(page, "to", "reader@example.test");
  await fillField(page, "subject", subject);
  await fillField(
    page,
    "body",
    "Sent by the end-to-end test through the local catcher.",
  );
  await page
    .locator("#root_credential_id")
    .selectOption({ label: `${credentialName} (smtp)` });
  await page.keyboard.press("Escape");

  await page
    .getByRole("button", { name: "Test workflow", exact: true })
    .click();
  await expect(tile(page, "email_1")).toHaveAttribute(
    "data-status",
    "succeeded",
    {
      timeout: 30_000,
    },
  );

  // The message arrived: one envelope to the reader, with the subject in the headers.
  await expect
    .poll(
      () =>
        catcher.messages().some((message) => message.data.includes(subject)),
      {
        timeout: 10_000,
      },
    )
    .toBe(true);
  const message = catcher
    .messages()
    .find((item) => item.data.includes(subject));
  expect(message?.to).toEqual(["reader@example.test"]);
});
