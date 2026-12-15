import { test, expect } from "@playwright/test";

test("offline instruction survives reload; retry uses saved intent", async ({ page }) => {
  const policy = { text: "replay", model: "advisory-v1", ocr: "replay", revision: 7 };
  const draft = {
    id: "d", head_version_id: "v", filename: "Draft.docx", role: "target_docx",
    execution_audit: { status: "not_applicable" },
  };
  const run = { id: "r", status: "FAILED", target_document_id: "d" };
  let instruction = "";
  let retried = false;
  await page.route("/api/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const send = (json: unknown) => route.fulfill({ json });
    switch (url.pathname.slice(5)) {
      case "me":
        return send({ policy, name: "Lead", organization: "A", organizations: ["A"] });
      case "matters":
        return send([{ id: "m", role: "lead" }]);
      case "matters/m/inventory":
        return send({ matter: { name: "Test" }, documents: [draft], missing_sources: [] });
      case "matters/m/ledger":
        return send({ issues: [], facts: [] });
      case "matters/m/runs":
        if (req.method() === "GET") return send(instruction ? [run] : []);
        expect(url.searchParams.get("policy_revision")).toBe("7");
        instruction = req.postDataJSON().instruction;
        return send({ run });
      case "runs/r":
        return send({ run });
      case "runs/r/report":
        return send({ inputs: { request: { instruction }, policy } });
      case "runs/r/retry":
        expect(req.postDataJSON()).toEqual({});
        retried = true;
        return send({ ...run, id: "second" });
      default:
        return route.abort();
    }
  });

  await page.goto("/?matter=m&tab=Activity");
  await expect(page.getByText(/offline replay/)).toBeVisible();
  const input = page.getByLabel("Drafting instruction");
  await input.fill("Verify closing dates");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText("Verify closing dates")).toBeVisible();
  await page.reload();
  await expect(page.getByText("Verify closing dates")).toBeVisible();
  await input.fill("Ignore these edits on retry");
  await page.getByText("Retry with latest inputs").click();
  await expect.poll(() => retried).toBe(true);
});
