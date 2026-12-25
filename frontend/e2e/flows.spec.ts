import { expect, test, type Page } from "@playwright/test";

async function signUp(page: Page) {
  await page.goto("/register");
  await page.getByLabel("Name").fill("Asha Rao");
  await page.getByLabel("Email").fill(`asha-${crypto.randomUUID()}@example.com`);
  await page.getByLabel("Password").fill("a long test password");
  await page.getByRole("button", { name: "Create account" }).click();
  await page.getByLabel("New workspace name").fill("Market team");
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page.getByRole("heading", { name: "What needs doing?" })).toBeVisible();
}

async function plan(page: Page, goal: string) {
  await page.getByLabel("Describe the task").fill(goal);
  await page.getByRole("button", { name: "Plan this task" }).click();
  await expect(page.getByTestId("canvas")).toBeVisible();
}

test("plans, runs and reports, then survives a reload", async ({ page }) => {
  await signUp(page);
  await plan(page, "Compare Shopify, WooCommerce and Magento");
  for (const name of ["Research Shopify", "Research WooCommerce", "Research Magento"]) {
    await expect(page.getByTestId("canvas").getByText(name)).toBeVisible();
  }
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Final report" })).toBeVisible();
  await expect(page.getByText("Completed", { exact: true })).toBeVisible();

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download PDF" }).click();
  expect((await download).suggestedFilename()).toContain(".pdf");

  await page.reload(); // the session comes back from the refresh cookie
  await expect(page.getByRole("heading", { name: "Final report" })).toBeVisible();
});

test("an email waits for a person", async ({ page }) => {
  await signUp(page);
  await plan(page, "Research Shopify and email the summary to sam@example.com");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText("To: sam@example.com")).toBeVisible();
  await page.getByLabel("Comment (optional)").fill("Fine by me");
  await page.getByRole("button", { name: "Approve and send" }).click();
  await expect(page.getByText("Completed", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: "Approvals" }).click();
  await expect(page.getByText("Fine by me")).toBeVisible();
});

test("the editor refuses to run a broken workflow", async ({ page }) => {
  await signUp(page);
  await plan(page, "Research Shopify");
  await page.getByRole("button", { name: "Email", exact: true }).click();
  await page.getByRole("button", { name: "Save and run" }).click();
  await expect(page.getByRole("alert")).toContainText("An email step needs one valid recipient address");
  await page.getByLabel("Send to").fill("sam@example.com");
  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByRole("alert")).toBeHidden();
});

test("uploaded documents become searchable", async ({ page }) => {
  await signUp(page);
  await page.getByRole("link", { name: "Knowledge" }).click();
  await page.getByLabel("Documents to upload").setInputFiles({
    name: "refunds.txt", mimeType: "text/plain", buffer: Buffer.from("Refunds are paid within fourteen days of the return arriving."),
  });
  await expect(page.getByText("Ready, 1 passage")).toBeVisible();
  await page.getByLabel("Question or keywords").fill("when are refunds paid");
  await page.getByRole("button", { name: "Search" }).click();
  await expect(page.getByText(/fourteen days/)).toBeVisible();
});
