import { expect, test } from "@playwright/test";
import { join } from "node:path";

test("offline workbook change, reload, PDF export and source navigation", async ({ page }) => {
  const quote = "Approved unit price: $12.50";
  const doc = {
    id: "d1", head_version_id: "v1", filename: "Pricing.xlsx", role: "target_xlsx",
    execution_audit: { status: "not_applicable" },
  };
  let version = "v1";
  let versionNum = 1;
  const run = {
    id: "r1", status: "COMPLETED", target_document_id: "d1",
    progress_json: { version_id: "v2", edits: 1, open_comments: 0, rejected: 0 },
  };
  const cells = (updated: boolean) => [
    { sheet: "Order", cell_ref: "A2", value: "3", formula: null, number_format: "General", editable: true, reason: "" },
    { sheet: "Order", cell_ref: "B2", value: updated ? "12.5" : "10", formula: null, number_format: "$0.00", editable: true, reason: "" },
    { sheet: "Order", cell_ref: "C2", value: updated ? "37.5" : "30", formula: "=A2*B2", number_format: "$0.00", editable: false, reason: "Formula cell" },
    { sheet: "Locked", cell_ref: "B2", value: "10", formula: null, number_format: "General", editable: false, reason: "Protected sheet" },
  ];
  await page.route("/api/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const send = (json: unknown) => route.fulfill({ json });
    const path = url.pathname.slice(5);
    if (path === "me") return send({ name: "Lead", organization: "Alder", organizations: ["Alder"] });
    if (path === "matters") return send([{ id: "m1", role: "lead" }]);
    if (path === "matters/m1/inventory")
      return send({ matter: { name: "Cedar" }, documents: [{ ...doc, head_version_id: version }], missing_sources: [] });
    if (path === "matters/m1/ledger") return send({ issues: [], facts: [], evidence_links: [], family_deltas: [] });
    if (path === "matters/m1/runs") {
      if (req.method() === "GET") return send(version === "v2" ? [run] : []);
      const body = req.postDataJSON();
      expect(body.mode).toBe("draft_only");
      expect(body.workbook.sheet).toBe("Order");
      expect(body.workbook.cell_ref).toBe("B2");
      expect(body.workbook.new_value).toBe(12.5);
      version = "v2";
      versionNum = 2;
      return send({ run });
    }
    if (path === "runs/r1") return send({ run });
    if (path === "runs/r1/events") return route.fulfill({ status: 200, contentType: "text/event-stream", body: "" });
    if (path === "documents/d1/history") return send({ head: version, versions: [], reviews: [] });
    if (path === `documents/d1/versions/${version}/review`)
      return send({ document: { ...doc, head_version_id: version }, version: { id: version, version_num: versionNum, metadata_json: {} }, clauses: [], download_url: "/api/download/" + version });
    if (path === `documents/d1/versions/${version}/workbook`)
      return send({
        document_id: "d1", version_id: version, version_num: versionNum, cells: cells(version === "v2"),
        sources: [{ span_id: "s1", version_id: "pv1", filename: "Approval.pdf", page: 1, text: quote }],
        input: version === "v2" ? { sheet: "Order", cell_ref: "B2", expected_old_value: 10, new_value: 12.5 } : undefined,
        citations: version === "v2" ? [{ span_id: "s1", verbatim_quote: quote, filename: "Approval.pdf", version: "pv1" }] : [],
      });
    if (path === "documents/d1/versions/v1/workbook/preview")
      return send({
        sheet: "Order", cell_ref: "B2", old_value: "10", new_value: "12.5", number_format: "$0.00",
        dependents: [{ sheet: "Order", cell_ref: "C2", formula: "=A2*B2", old_value: "30", new_value: "37.5", number_format: "$0.00" }],
      });
    if (path === "documents/d1/exports")
      return send({ export_document_id: "e1", blob_sha256: "a".repeat(64), download_url: "/api/download/pdf1", target_format: "pdf" });
    if (path === "sources/pv1/spans/s1")
      return send({
        span: { id: "s1", text: quote, extraction_mode: "native", kind: "pdf_native_text", locator: { kind: "pdf", page: 1, bboxes: [] } },
        document_id: "p1", filename: "Approval.pdf",
      });
    return route.abort();
  });

  await page.goto("/?matter=m1");
  await expect(page.locator('option[value="full"]')).toBeDisabled();
  await page.getByLabel("Workbook cell").selectOption("Order!B2");
  await page.getByLabel("Replacement value").fill("12.5");
  await page.getByRole("button", { name: "Preview change" }).click();
  await expect(page.getByText(/Order!C2 \(=A2\*B2\).*37\.5/)).toBeVisible();
  await page.getByRole("button", { name: "Apply input change" }).click();
  await expect(page.getByText("Version 2")).toBeVisible();

  await page.reload();
  await expect(page.getByText("Version 2")).toBeVisible();
  await expect(page.getByText("Order!B2: 10 → 12.5")).toBeVisible();
  await page.getByRole("button", { name: "Export PDF" }).click();
  await expect(page.getByRole("link", { name: "Download PDF" })).toBeVisible();
  await page.getByRole("button", { name: /Source: Approval\.pdf/ }).click();
  await expect(page.locator(".drawer").getByRole("heading", { name: "Approval.pdf" })).toBeVisible();
  await expect(page.locator(".drawer").getByText(quote)).toBeVisible();
});

test("real durable stack workbook change, reload, PDF export and source canvas", async ({ page }) => {
  test.skip(process.env.REAL_EXCEL !== "1", "Set REAL_EXCEL=1 with durable API + worker + Calc");
  test.setTimeout(120000);
  const root = process.env.EXCEL_FIXTURE_DIR || "/tmp/run4e";
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.goto("/");
  await page.getByLabel("Matter name").fill("Cedar Real Browser");
  await page.getByText("Create matter").click();
  const inputs = page.locator("input[type=file]");
  await inputs.first().setInputFiles(join(root, "Pricing.xlsx"));
  await inputs.last().setInputFiles([join(root, "Approval.pdf"), join(root, "Original.xlsx")]);
  await expect(page.getByLabel("Workbook cell")).toBeEnabled({ timeout: 45000 });
  await expect(page.locator('option[value="full"]')).toBeDisabled();
  await page.getByLabel("Workbook cell").selectOption("Order!B2");
  await page.getByLabel("Replacement value").fill("12.5");
  await expect(page.getByLabel("Source citation")).toContainText("Approval.pdf", { timeout: 30000 });
  await page.getByRole("button", { name: "Preview change" }).click();
  await expect(page.getByText(/Order!C2 \(=A2\*B2\).*37\.5/)).toBeVisible();
  await page.getByRole("button", { name: "Apply input change" }).click();
  await expect(page.getByText("Version 2")).toBeVisible({ timeout: 60000 });
  await page.reload();
  await expect(page.getByText("Version 2")).toBeVisible({ timeout: 15000 });
  await expect(page.getByText("Order!B2: 10 → 12.5")).toBeVisible();
  await expect(page.locator("table")).toContainText("37.5");
  await expect(page.locator("table")).toContainText("$0.00");
  await page.getByRole("button", { name: "Export PDF" }).click();
  const pdf = page.getByRole("link", { name: "Download PDF" });
  await expect(pdf).toBeVisible({ timeout: 30000 });
  const pdfFile = await page.request.get((await pdf.getAttribute("href"))!);
  expect((await pdfFile.body()).subarray(0, 5).toString()).toBe("%PDF-");
  await page.getByRole("button", { name: /Source: Approval\.pdf/ }).click();
  await expect(page.locator('canvas[data-rendered="true"]').first()).toBeVisible({ timeout: 15000 });
  expect(errors).toEqual([]);
});
