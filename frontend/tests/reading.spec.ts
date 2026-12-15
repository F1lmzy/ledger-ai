import { test, expect } from "@playwright/test";

test("inspect an unresolved crop and dispute the original reading", async ({ page }) => {
  const state = { human: "pending", fingerprint: "abc", writable: true };
  const issue = { id: "i", state: "OPEN", severity: "WARNING", issue_type: "OPEN_ITEM",
    resolution_json: { reading: "s", version: "v" } };
  await page.route("/api/**", async (route) => {
    const req = route.request();
    const send = (json: unknown) => route.fulfill({ json });
    switch (new URL(req.url()).pathname.slice(5)) {
      case "me":
        return send({ name: "Lead", organization: "A", organizations: ["A"] });
      case "matters":
        return send([{ id: "m", role: "lead" }]);
      case "matters/m/inventory":
        return send({ matter: { name: "Test" }, documents: [], missing_sources: [] });
      case "matters/m/ledger":
        return send({ issues: [issue], facts: [], evidence_links: [] });
      case "sources/v/spans/s":
        return send({ span: { id: "s", version_id: "v", text: "$18,250", locator: { kind: "pdf", page: 2 } },
          crop_image_url: "/api/crop" });
      case "crop":
        return route.fulfill({ contentType: "image/svg+xml",
          body: '<svg xmlns="http://www.w3.org/2000/svg"><text y="20">$18,520</text></svg>' });
      case "sources/v/spans/s/reading":
        if (req.method() === "GET") return send(state);
        expect(req.postDataJSON()).toMatchObject({ fingerprint: "abc", action: "disputed", correction: "$18,520" });
        return send({ ...state, ...req.postDataJSON(), human: "disputed" });
      default:
        return route.abort();
    }
  });
  await page.goto("/?matter=m&tab=Issues");
  await page.getByText("Inspect crop").click();
  await page.getByLabel("Suggested correction").fill("$18,520");
  await expect(page.getByText("Confirm transcript")).toBeDisabled();
  await page.getByText("Dispute reading").click();
  await expect(page.getByText("Image reading: disputed")).toBeVisible();
  await expect(page.locator("blockquote")).toHaveText("$18,250");
});
