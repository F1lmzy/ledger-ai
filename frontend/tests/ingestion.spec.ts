import { expect, test } from "@playwright/test";

test("30 transfers can finish before indexing; status recovers after reload", async ({ page }) => {
  const jobs: { token: string; filename: string; state: string }[] = [];
  let transfers = 0, peak = 0, serial = 0, inventories = 0;
  const unexpected: string[] = [];
  await page.route("/api/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const reply = (json: unknown) => route.fulfill({ json });
    if (path === "/api/me") return reply({
      name: "Lead", organization: "Firm", organizations: ["Firm"], async_ingestion: true,
    });
    if (path === "/api/matters") return reply([{ id: "m", role: "lead" }]);
    if (path.endsWith("/inventory")) {
      inventories++;
      return reply({ matter: { name: "Batch" }, documents: [], missing_sources: [] });
    }
    if (path.endsWith("/ledger")) return reply({
      facts: [], issues: [], evidence_links: [], family_deltas: [],
    });
    if (path.endsWith("/runs")) return reply([]);
    if (path.endsWith("/ingestions")) return reply(jobs);
    if (path.endsWith("/upload-url")) {
      return reply({ upload_url: "/api/uploads/" + ++serial, required_headers: {} });
    }
    if (path.startsWith("/api/uploads/")) {
      expect(req.headers().prefer).toBe("respond-async");
      peak = Math.max(peak, ++transfers);
      await new Promise((resolve) => setTimeout(resolve, 25));
      transfers--;
      const token = path.split("/").pop()!;
      jobs.push({ token, filename: token + ".pdf", state: "queued" });
      return route.fulfill({ status: 202, json: { token } });
    }
    unexpected.push(path);
    return route.fulfill({ status: 404 });
  });

  await page.goto("/?matter=m");
  await expect(page.getByText("Lead · Firm")).toBeVisible();
  await page.locator("input[multiple]").setInputFiles(Array.from({ length: 30 }, (_, i) => ({
    name: i + ".pdf", mimeType: "application/pdf", buffer: Buffer.from("test"),
  })));
  await expect(page.getByText(/Stored in the last 24 hours: 30/)).toBeVisible();
  expect(peak).toBeGreaterThan(1);
  expect(peak).toBeLessThanOrEqual(3);
  expect(inventories).toBe(1);
  expect(jobs.length).toBe(30);
  await expect(page.getByLabel("Run mode")).toBeDisabled();
  await page.reload();
  await expect(page.getByText(/Queued: 30/)).toBeVisible();
  jobs[1].state = "ready";
  await expect.poll(() => inventories, { timeout: 9000 }).toBe(3);
  await expect(page.getByLabel("Run mode")).toBeDisabled();
  for (const job of jobs) job.state = "ready";
  jobs[0].state = "failed";
  await expect(page.getByText(/Ready: 29/)).toBeVisible({ timeout: 9000 });
  await expect(page.getByRole("alert")).toContainText(jobs[0].filename);
  await expect(page.getByLabel("Run mode")).toBeEnabled();
  await expect.poll(() => inventories).toBe(4);
  expect(unexpected).toEqual([]);
});
