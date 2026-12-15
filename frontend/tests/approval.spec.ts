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
  await page.getByText("material blank ↗").first().click();
  await expect(page.locator("section:focus")).toContainText("[TBD]");
});
