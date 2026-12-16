import { expect, test } from "@playwright/test";
import { readdirSync } from "node:fs";
import { basename, join } from "node:path";

test("data room → native changes → scanned source → both downloads", async ({
  page,
}) => {
  test.skip(
    !process.env.FULL_ROOM,
    "Set FULL_ROOM=1 with the offline API running",
  );
  test.setTimeout(1800000);

  const root = process.env.DATA_ROOM_DIR || "/nonexistent/data-room";
  const files = readdirSync(root, { recursive: true, encoding: "utf8" }).map(
    (p) => join(root, p),
  );
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await page.getByLabel("Matter name").fill("Series A review");
  await page.getByText("Create matter").click();

  const inputs = page.locator("input[type=file]");
  await inputs.first().setInputFiles(files.filter((p) => p.endsWith(".docx")));
  const sources = files
    .filter((p) => /\.(pdf|xlsx)$/.test(p))
    .map((p) =>
      p.includes("Section 83(b) Election Form")
        ? join("../docs/static-sources", basename(p))
        : p,
    );
  expect(sources).toHaveLength(37);
  await inputs.last().setInputFiles(sources);

  const run = page.getByRole("button", { name: "Run", exact: true });
  await expect(run).toBeEnabled({ timeout: 1200000 });
  await expect(
    page.locator('select[aria-label="Document"] option'),
  ).toHaveCount(38);
  await expect(page.getByRole("alert")).toHaveCount(0);

  await run.click();
  await expect(
    page.getByText("Requires counsel review", { exact: true }).first(),
  ).toBeVisible({ timeout: 360000 });
  await expect(page.locator('ins[title="ledger-ai"]').first()).toBeAttached();
  await expect(page.locator('ins[title="R. Alvarez"]').first()).toBeAttached();

  await page
    .locator('button[title*="Securities: Series A Preferred Stock"]')
    .first()
    .click();
  await expect(
    page.locator('aside canvas[data-rendered="true"]').first(),
  ).toBeVisible({ timeout: 60000 });

  await page.getByRole("button", { name: /blocking issues/ }).click();
  const scan = page
    .locator("aside article")
    .filter({ hasText: "Term Sheet.pdf p.2" })
    .first();
  await scan.getByText("Inspect crop").click();
  await expect(page.locator("aside")).toContainText("OCR scan", {
    timeout: 30000,
  });
  await expect(page.locator("aside")).toContainText("Image reading: pending");

  const word = page.getByRole("link", { name: "Download", exact: true });
  const wordFile = await page.request.get((await word.getAttribute("href"))!);
  expect((await wordFile.body()).subarray(0, 2).toString()).toBe("PK");

  await page.getByRole("button", { name: /Export PDF/ }).click();
  const pdf = page.getByText("Download PDF");
  await expect(pdf).toBeVisible({ timeout: 120000 });
  const pdfFile = await page.request.get((await pdf.getAttribute("href"))!);
  expect((await pdfFile.body()).subarray(0, 5).toString()).toBe("%PDF-");

  expect(errors).toEqual([]);
});
