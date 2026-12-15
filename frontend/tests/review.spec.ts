import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";

test("partial review across local assignments and a durable Word source link", async ({ browser, page }) => {
  test.skip(!process.env.REVIEW_SEED, "Run evals.review on an isolated stack first");
  test.setTimeout(120000);
  page.setDefaultTimeout(15000);
  const { mid, pid, did } = JSON.parse(process.env.REVIEW_SEED!);
  const path = "/api/proposals/" + pid;
  const url = "/?matter=" + mid + "&tab=Queue";
  const api = page.request;
  const as = (user: string) => ({ "X-Local-User": user });
  async function grant(user: string, role: string) {
    const { principal } = await (await api.get("/api/me", { headers: as(user) })).json();
    const res = await api.put("/api/admin/" + mid + "/assignments/" + principal + "?role=" + role);
    expect(res.ok()).toBeTruthy();
  }
  async function decide(p: Page, action: string, reason: string) {
    await p.getByLabel("Decision reason").fill(reason);
    await p.getByRole("button", { name: action, exact: true }).click();
    await expect(p.locator("article").getByText(action + ": " + reason, { exact: false })).toBeVisible();
  }
  await grant("counsel", "contributor");
  await grant("viewer", "viewer");
  const counsel = await browser.newPage({ extraHTTPHeaders: as("counsel") });
  const viewer = await browser.newPage({ extraHTTPHeaders: as("viewer") });
  await viewer.goto(url);
  await expect(viewer.getByText("Read only", { exact: true })).toBeVisible();
  await expect(viewer.getByLabel("Decision reason")).toHaveCount(0);
  expect((await viewer.request.post(path + "/recommend", { data: {} })).status()).toBe(403);
  await counsel.goto(url);
  await decide(counsel, "accept", "Confirmed against terms");
  await counsel.getByLabel("Filter changes").press("Alt+ArrowDown");
  await expect(counsel.locator("article").getByText(/characters 39–/)).toBeVisible();
  await decide(counsel, "reject", "Retain this placeholder");
  await counsel.reload();
  await expect(counsel.getByText(/2 remaining/)).toBeVisible();
  expect((await counsel.request.post(path + "/apply", { data: { revision: 2 } })).status()).toBe(403);
  await counsel.getByRole("button", { name: /Closing-window.pdf/ }).click();
  await expect(counsel.getByRole("heading", { name: "Closing-window.pdf" })).toBeVisible();
  await page.goto(url);
  await page.getByLabel("Filter changes").selectOption("branch_review");
  await expect(page.getByText(/PROTECTED_REVISION/).first()).toBeVisible();
  await expect(page.getByRole("button", { name: "accept", exact: true })).toBeDisabled();
  await page.getByLabel("Filter changes").selectOption("Remaining");
  await decide(page, "request-alternative", "Capitalize");
  await page.getByLabel("Alternative wording").fill("90 DAYS");
  await page.getByLabel("Decision reason").fill("Defined style");
  await page.getByText("Check and propose alternative").click();
  await expect(page.locator("article ins")).toHaveText("90 DAYS", { timeout: 25000 });
  await decide(page, "accept", "Approved capitalization");
  await page.getByText("Publish selection (2)").click();
  await page.getByText("Publish tracked changes").click();
  await expect(page.getByText(/Published tracked version/)).toBeVisible({ timeout: 25000 });
  const replay = await api.post(path + "/apply", { data: { revision: 5 } });
  expect(replay.ok()).toBeTruthy();
  const { version } = await replay.json();
  const history = await (await api.get("/api/documents/" + did + "/history")).json();
  expect(history.versions).toHaveLength(2);
  const bytes = await (await api.get("/api/download/" + version)).body();
  const link = execFileSync("python3", ["-c", [
    "import io,sys,zipfile,xml.etree.ElementTree as ET",
    "z=zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read()))",
    "print(ET.fromstring(z.read('word/_rels/comments.xml.rels'))[0].get('Target'))",
  ].join(";")], { input: bytes }).toString().trim();
  await viewer.goto(link);
  await expect(viewer.getByRole("heading", { name: "Closing-window.pdf" })).toBeVisible();
  await viewer.reload();
  await expect(viewer.getByRole("heading", { name: "Closing-window.pdf" })).toBeVisible();
  await grant("viewer", "revoke");
  const key = new URL(link).searchParams.get("evidence");
  expect((await viewer.request.get("/api/matters/" + mid + "/evidence/" + key)).status()).toBe(404);
  await viewer.close();
  await counsel.close();
});
