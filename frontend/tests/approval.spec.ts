import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { expect, test, type Page } from "@playwright/test";

async function upload(page: Page, text: string) {
  const python = process.env.APPROVAL_PYTHON;
  test.skip(!python, "Use a local recovery API and Python with python-docx");
  const buffer = execFileSync(python!, [
    "-c",
    "import sys,docx;d=docx.Document();d.add_paragraph(sys.argv[1]);d.save(sys.stdout.buffer)",
    text,
  ]);
  await page.goto("/");
  await page.getByLabel("Matter name").fill("Synthetic distribution test");
  await page.getByText("Create matter").click();
  await page.locator("input[type=file]").first().setInputFiles({
    name: "Notice.docx",
    mimeType: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    buffer,
  });
  await page.getByText("Review draft · Distribution:").click();
  await expect(page.getByText("Distribution checklist")).toBeVisible();
}

test("a pending material blank links to its paragraph without removing review export", async ({ page }) => {
  await upload(page, "Amount: [TBD]");
  await expect(page.getByText("material blank ↗").first()).toBeVisible();
  await expect(page.getByText("Export PDF · review")).toBeEnabled();
  await expect(page.getByText("Download approval preview")).toBeDisabled();
  await page.getByText("material blank ↗").first().click();
  await expect(page.locator("section:focus")).toContainText("[TBD]");
});

test("lead approves exactly the downloaded preview", async ({ page }) => {
  await upload(page, "Written notice is required.");
  const preview = page.getByText("Download approval preview");
  await expect(preview).toBeDisabled();
  await page.getByLabel(/Accept all inline/).check();
  const [file] = await Promise.all([page.waitForEvent("download"), preview.click()]);
  const digest = createHash("sha256").update(readFileSync(await file.path())).digest("hex");
  await expect(page.getByText(new RegExp(digest))).toBeVisible();
  await page.getByText(/Approve for distribution/).click();
  const link = page.getByText("Download approved PDF");
  const [approved] = await Promise.all([page.waitForEvent("download"), link.click()]);
  expect(approved.suggestedFilename()).toMatch(/^approved-/);
  expect(readFileSync(await approved.path())).toEqual(readFileSync(await file.path()));
  await page.reload();
  await expect(link).toBeVisible();
});
