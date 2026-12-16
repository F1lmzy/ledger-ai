import { expect, test, type Page } from "@playwright/test";

const text = "Financial statements for the fiscal year ended [______ __], 20[_] and as of [______ __], 20[_] (the “Balance Sheet Date”) and for the [___]-month period ended on that date.";
const note = "Agent Open Item · Financial records: Confirm the reporting period and disclosure exceptions.";
const doc = {
  id: "draft", filename: "Purchase agreement.docx", head_version_id: "v2", role: "target_docx",
};
const source = {
  span_id: "s1", version: "pinned", filename: "Funding (final).xlsx", verbatim_quote: "$80,000",
  locator: { kind: "xlsx", sheet: "Plan", cell_ref: "AA80" },
};
const fill = {
  anchor: { id: "amount", section_path: "1.2 / Capitalization" },
  accepted_text: "Outstanding options: 80,000.", rejected_text: "Outstanding options: [___].",
  raw_html: 'Outstanding options: <del data-author="ledger-ai">[___]</del><ins data-author="ledger-ai">80,000</ins>.',
  has_agent_revisions: true, cited_span_ids: ["s1"], linked_issue_ids: [],
  comments: [
    { author: "ledger-ai", text: 'Filled “80,000” for [___] — Option count.\nSource: Funding (final).xlsx (Plan!AA80) — “$80,000”' },
    { author: "Counsel", text: "Confirm the plan date." },
  ],
};
const dates = {
  anchor: { id: "dates", section_path: "2.1 / Financial statements" },
  accepted_text: text, rejected_text: text, cited_span_ids: [], linked_issue_ids: ["ticket"],
  comments: [{ author: "ledger-ai", text: note }, { author: "ledger-ai", text: note }],
};

async function matter(page: Page, role = "lead") {
  const state = { approved: false, closed: false, edits: [] as Record<string, unknown>[] };
  await page.route("/api/**", async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const send = (json: unknown) => route.fulfill({ json });
    if (path === "/api/me") return send({ name: "Counsel", organization: "Alder", organizations: ["Alder"] });
    if (path === "/api/matters") return send([{ id: "m", role }]);
    if (path.endsWith("/inventory")) {
      return send({ matter: { name: "Series A financing" }, documents: [doc], missing_sources: [] });
    }
    if (path.endsWith("/ledger")) return send({
      facts: [], evidence_links: [], family_deltas: [],
      issues: [{ id: "ticket", state: state.closed ? "RESOLVED" : "OPEN", issue_type: "OPEN_ITEM",
        description: note, severity: "WARNING", resolution_json: {} }],
    });
    if (path.endsWith("/review")) return send({
      document: doc, clauses: [fill, dates], edit_dependencies: "current",
      approved_fill_anchors: state.approved ? ["amount"] : [],
      version: { id: "v2", version_num: 2, metadata_json: { edits: [
        { anchor: "old", result_anchor: "amount", citations: [source], replacement: "80,000" },
      ] } },
    });
    if (path.endsWith("/v2/fill-review")) {
      expect(req.postDataJSON().anchor).toBe("amount");
      state.approved = req.postDataJSON().approved;
      return send({ approved_fill_anchors: state.approved ? ["amount"] : [] });
    }
    if (path.endsWith("/ticket/resolve")) {
      expect(req.postDataJSON()).toMatchObject({ state: "RESOLVED", resolution_note: "Checked" });
      state.closed = true;
      return send({});
    }
    if (path.endsWith("/draft/edits")) {
      state.edits.push(req.postDataJSON());
      return route.fulfill({ status: 409, json: { detail: "Draft changed" } });
    }
    if (path.endsWith("/pinned/spans/s1")) {
      if (req.url().includes("?quote=")) return route.fulfill({ status: 422 });
      return send({ document_id: "book", filename: source.filename,
        span: { id: "s1", version_id: "pinned", text: "80000", locator: source.locator } });
    }
    if (path.endsWith("/book/versions/pinned/workbook")) {
      return send({ version_id: "pinned", cells: [
        { sheet: "Old", cell_ref: "AA80", value: "Wrong sheet" },
        { sheet: "Plan", cell_ref: "Z80", value: "Options" },
        { sheet: "Plan", cell_ref: "AA80", value: "80000", formula: "=SUM(AA1:AA79)" },
      ] });
    }
    return send([]);
  });
  await page.goto("/?matter=m");
  return state;
}

test("approve, inspect and reopen a fill without hiding counsel notes", async ({ page }) => {
  await matter(page);
  await page.getByRole("button", { name: "Approve fill" }).click();
  await expect(page.locator(".margin-fill")).toHaveCount(0);
  await expect(page.locator(".clause-approved mark")).toHaveText("80,000");
  await expect(page.getByText("Confirm the plan date.")).toBeVisible();
  await page.reload();
  await expect(page.locator(".clause-approved del")).toHaveCount(0);
  await page.getByRole("button", { name: "Inspect approved source fill" }).click();
  await page.getByRole("button", { name: "Reopen fill" }).click();
  await expect(page.locator(".margin-fill")).toBeVisible();
});

test("one form for repeated date slots, retained after failure, and an inline ticket decision", async ({ page }) => {
  const state = await matter(page);
  const clause = page.locator("#dates");
  await expect(clause.locator(".inline-custom-block")).toHaveCount(1);
  await expect(clause.locator(".inline-blank-row")).toHaveCount(5);
  await expect(clause).not.toContainText("[blank]");
  await expect(clause.locator(".margin-body")).toHaveCount(1);
  await clause.getByRole("button", { name: /Go to blank 2/ }).click();
  const fiscalYear = clause.getByLabel(/Fill blank 2: Fiscal year/);
  await expect(fiscalYear).toBeFocused();
  await expect(clause.getByLabel(/Fill blank 3: Balance sheet date/)).toBeVisible();
  await fiscalYear.fill("24");
  const reading = page.getByRole("button", { name: "Reading view" });
  await reading.click();
  await expect(fiscalYear).toBeHidden();
  await expect(clause).toContainText(text);
  await reading.click();
  await expect(fiscalYear).toHaveValue("24");
  await clause.getByLabel(/Fill blank 4: Balance sheet year/).fill("25");
  await clause.getByRole("button", { name: "Apply changes (2)" }).click();
  await expect(page.getByRole("alert")).toContainText("Draft changed");
  await expect(fiscalYear).toHaveValue("24");
  expect(state.edits[0]).toMatchObject({
    base: "v2", dependencies: "current", anchor: "dates", expected: text,
    replacement: text.replace("20[_]", "2024").replace("20[_]", "2025"),
    terms: [
      { start: text.indexOf("[_]"), expected: "[_]", value: "24" },
      { start: text.lastIndexOf("[_]"), expected: "[_]", value: "25" },
    ],
  });
  await clause.getByText("Record decision").click();
  await clause.getByLabel("Reason for review").fill("Checked");
  await clause.getByRole("button", { name: "Save without editing text" }).click();
  await expect(clause.getByText("Record decision")).toHaveCount(0);
  await expect(fiscalYear).toHaveValue("24");
  await expect(page.locator(".drawer")).toHaveCount(0);
});

test("reconciliation opens the pinned worksheet, not a similarly valued cell", async ({ page }) => {
  await matter(page);
  await page.getByRole("button", { name: /Funding .*Plan!AA80/ }).click();
  await expect(page.locator(".drawer")).toContainText("quote did not match");
  const cell = page.locator("td[aria-current=true]");
  await expect(cell).toHaveText("80000");
  await expect(cell).toBeInViewport();
  await expect(page.locator(".sheet-preview")).toContainText("=SUM(AA1:AA79)");
  await expect(page.locator(".sheet-preview")).not.toContainText("Wrong sheet");
  await page.getByRole("button", { name: "Close panel" }).click();
  await expect(page.locator(".margin-fill")).toBeVisible();
});

test("saving a term keeps drafts in unrelated clauses and stays in review", async ({ page }) => {
  await matter(page);
  const next = { ...doc, head_version_id: "v3" };
  const draft = { ...dates, anchor: { id: "term", section_path: "2.2" },
    accepted_text: "Payment in [___] days.", rejected_text: "Payment in [___] days.",
    comments: [], linked_issue_ids: [] };
  let saved = false;
  await page.route("**/draft/versions/*/review", route => route.fulfill({ json: {
    document: saved ? next : doc, edit_dependencies: "current",
    version: { id: saved ? "v3" : "v2", version_num: saved ? 3 : 2, metadata_json: {} },
    clauses: [dates, saved ? { ...draft, accepted_text: "Payment in 60 days." } : draft],
  } }));
  await page.route("**/draft/edits", route => {
    saved = true;
    return route.fulfill({ json: { id: "v3" } });
  });
  await page.route("**/inventory", route => route.fulfill({ json: {
    matter: { name: "Series A" }, documents: [saved ? next : doc], missing_sources: [],
  } }));
  await page.reload();
  const pending = page.getByLabel(/Fill blank 2: Fiscal year/);
  await pending.fill("24");
  await page.locator("#term input").fill("60");
  await page.locator("#term").getByText("Apply changes").click();
  await expect(page.locator("#term ins")).toHaveText("Payment in 60 days.");
  await expect(pending).toHaveValue("24");
  await expect(page.locator(".drawer")).toHaveCount(0);
});

test("a viewer can navigate but cannot approve or edit", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 760 });
  await matter(page, "viewer");
  await page.getByRole("button", { name: "Next review" }).click();
  await expect(page.locator("#amount")).toBeFocused();
  await expect(page.getByText("Approve fill")).toHaveCount(0);
  await expect(page.locator(".inline-custom-block")).toHaveCount(0);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});

test("workspace keeps scrolling inside the draft pane without an outer page scroll", async ({ page }) => {
  const longClauses = Array.from({ length: 30 }, (_, i) => ({
    anchor: { id: `c${i}`, section_path: `${i + 1}. Section ${i + 1}` },
    accepted_text: `Clause ${i + 1}: ` + "Long agreement clause text for scroll testing. ".repeat(6),
    rejected_text: `Clause ${i + 1}: ` + "Long agreement clause text for scroll testing. ".repeat(6),
    cited_span_ids: [],
    linked_issue_ids: [],
    comments: [],
  }));
  await matter(page);
  await page.route("**/review", route => route.fulfill({ json: {
    document: doc, clauses: longClauses, approved_fill_anchors: [],
    version: { id: "v2", version_num: 2, metadata_json: {} },
  } }));
  await page.reload();
  await expect(page.locator(".paper")).toBeVisible();
  for (const viewport of [{ width: 1280, height: 800 }, { width: 850, height: 800 }, { width: 375, height: 760 }]) {
    await page.setViewportSize(viewport);
    const metrics = await page.evaluate(() => {
      const pane = document.querySelector(".draft > .scroll")!;
      return {
        docScrollH: document.documentElement.scrollHeight,
        viewportH: window.innerHeight,
        paneClientH: pane.clientHeight,
        paneScrollH: pane.scrollHeight,
      };
    });
    expect(metrics.docScrollH).toBeLessThanOrEqual(metrics.viewportH);
    expect(metrics.paneScrollH).toBeGreaterThan(metrics.paneClientH);
  }
});
