import { expect, test } from "@playwright/test";
import { readdirSync } from "node:fs";
import { join } from "node:path";

test("ONLYOFFICE: save the SPA, review the branch and reconcile its text", async ({
  page,
  baseURL,
}) => {
  test.skip(
    !process.env.NATIVE_EDITOR,
    "Requires the isolated ONLYOFFICE stack",
  );
  test.setTimeout(300_000);
  page.setDefaultTimeout(60_000);
  if (
    baseURL &&
    !["localhost", "127.0.0.1"].includes(new URL(baseURL).hostname)
  ) {
    // The test runner can reach the server's loopback; a remote browser cannot.
    await page.route(/^https?:\/\/(localhost|127\.0\.0\.1)(:|\/)/, (route) =>
      route.abort(),
    );
  }
  await expect
    .poll(
      async () => {
        const response = await page.request
          .get(
            `http://localhost:${process.env.OFFICE_PORT || 18082}/healthcheck`,
          )
          .catch(() => null);
        return response?.ok() && (await response.text());
      },
      { timeout: 150_000 },
    )
    .toBe("true");
  await expect
    .poll(async () => (await page.request.get("/api/matters")).ok(), {
      timeout: 60000,
    })
    .toBe(true);
  const root = process.env.DATA_ROOM_DIR || "/nonexistent/data-room";
  await page.goto("/");
  await page.getByLabel("Matter name").fill("Native counsel review");
  await page.getByText("Create matter", { exact: true }).click();
  await page
    .locator("input[type=file]")
    .first()
    .setInputFiles(process.env.REVIEW_NATIVE || join(root, readdirSync(root).find((p) => p.endsWith(".docx"))!));
  await page.getByRole("button", { name: "Edit in ONLYOFFICE" }).click();
  const office = page.frameLocator("iframe").first();
  await office.locator("#editor_sdk canvas").first().waitFor();
  await office
    .getByText("Got it", { exact: true })
    .first()
    .click({ timeout: 5000 })
    .catch(() => {});
  await page.keyboard.press("Escape");
  await page.keyboard.press("Control+Home");
  await page.keyboard.type("Counsel review required before execution. ", {
    delay: 60,
  });
  await page.keyboard.press("Control+s");
  const pending = page.getByRole("button", { name: /onlyoffice.*Pending/ });
  await page.getByText("Back to review").click();
  await pending.first().click();
  await page.getByText("Compare with canonical").click();
  await expect(
    page
      .getByText("Counsel review required before execution. Preliminary Note")
      .first(),
  ).toBeVisible({ timeout: 30000 });
  await page.getByText("Apply text only as tracked changes").click();
  await page.getByRole("button", { name: /reconcile.*Canonical/ }).waitFor();
  await page.reload();
  await page.getByRole("button", { name: /reconcile.*Canonical/ }).waitFor();
  await expect(
    page.locator('ins[title="Counsel: Partner"]').first(),
  ).toBeVisible();
  await page.getByText("Export PDF").click();
  await page.getByText("Download PDF").waitFor();
});
