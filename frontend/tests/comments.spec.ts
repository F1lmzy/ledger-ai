import { expect, test } from "@playwright/test";

const MID = "11111111-1111-1111-1111-111111111111";
const DOC = "22222222-2222-2222-2222-222222222222";
const VER = "33333333-3333-3333-3333-333333333333";
const SRC_VER = "44444444-4444-4444-4444-444444444444";
const SPAN_ID = "9e8abc3b-4863-5bf1-b855-49842ae37f9d";
const ANCHOR_ID = "55555555-5555-5555-5555-555555555555";

test("Inline sources hide raw UUIDs, identify the edit and open the exact PDF line", async ({
  page,
}) => {
  const doc = {
    id: DOC,
    matter_id: MID,
    head_version_id: VER,
    original_blob_sha256: "a".repeat(64),
    filename: "SPA.docx",
    mime_type:
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    role: "target_docx",
    created_at: "2026-12-15T00:00:00Z",
    execution_audit: { status: "unknown", summary: "" },
  };
  await page.route("**/api/**", async (route) => {
    const url = new URL(route.request().url());
    const p = url.pathname;
    const ok = (body: unknown) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(body),
      });
    if (p === "/api/me") {
      return ok({
        name: "Lead",
        organization: "Alder",
        organizations: ["Alder"],
        native_editor: true,
        async_ingestion: true,
      });
    }
    if (p === "/api/matters") return ok([{ id: MID, role: "lead" }]);
    if (p.endsWith("/inventory")) {
      return ok({ matter: { name: "Helioform" }, documents: [doc], missing_sources: [] });
    }
    if (p.endsWith("/ledger")) {
      return ok({
        matter_id: MID,
        facts: [],
        issues: [],
        evidence_links: [],
        family_deltas: [],
      });
    }
    if (p.endsWith("/ingestions") || p.endsWith("/runs") || p.endsWith("/proposals") || p.endsWith("/versions")) {
      return ok([]);
    }
    if (p.endsWith("/review")) {
      return ok({
        document: doc,
        version: {
          id: VER,
          document_id: DOC,
          version_num: 2,
          blob_sha256: "b".repeat(64),
          created_at: "2026-12-15T00:00:00Z",
          metadata_json: {
            edits: [
              {
                anchor: ANCHOR_ID,
                result_anchor: ANCHOR_ID,
                original: "[___]",
                replacement: "$12,000,000",
                fact: "lead_cash",
                disposition: "FILLED_FROM_SOURCE",
                citations: [
                  {
                    span_id: SPAN_ID,
                    verbatim_quote: "Lead Investor will invest $12,000,000 at Initial Closing.",
                    version: SRC_VER,
                    filename: "Helioform - Series A Term Sheet.pdf",
                    locator: { kind: "pdf", page: 1 },
                  },
                ],
              },
            ],
          },
        },
        clauses: [
          {
            anchor: {
              id: ANCHOR_ID,
              document_id: DOC,
              para_id: "11111111",
              section_path: "Section 1.1",
            },
            accepted_text: "Aggregate purchase price of $12,000,000.",
            rejected_text: "Aggregate purchase price of [___].",
            raw_html: "",
            has_agent_revisions: true,
            has_prior_revisions: false,
            cited_span_ids: [SPAN_ID],
            linked_issue_ids: [],
            comments: [
              {
                author: "ledger-ai",
                text: `Helioform - Series A Term Sheet.pdf · p.1 · native: “Lead Investor will invest $12,000,000 at Initial Closing.” [${SPAN_ID}]`,
              },
            ],
          },
        ],
        spans: [],
        exhibits: {},
        inventory: {},
      });
    }
    if (p.includes(`/api/sources/${SRC_VER}/spans/${SPAN_ID}`)) {
      return ok({
        filename: "Helioform - Series A Term Sheet.pdf",
        source_download_url: "/api/download/" + SRC_VER,
        crop_image_url: null,
        span: {
          id: SPAN_ID,
          version_id: SRC_VER,
          kind: "pdf_native_text",
          text: "Summary of Principal Terms.\nLead Investor will invest $12,000,000 at Initial Closing.\nPost-money valuation $96,000,000.",
          text_hash: "c".repeat(64),
          extraction_mode: "native",
          verified_against_image: false,
          locator: {
            kind: "pdf",
            page: 1,
            bboxes: [],
          },
        },
      });
    }
    return ok({});
  });

  await page.goto(`/?matter=${MID}`);
  // The fill sits in the same clause; show the redline once, not again in the note.
  const marginCard = page.locator(".margin-card").first();
  await expect(marginCard).toBeVisible();
  await expect(page.locator(".clause-row").filter({ has: marginCard })).toHaveCount(1);
  await expect(marginCard).not.toContainText(SPAN_ID);
  await expect(marginCard).toContainText("Filled from source");
  await expect(page.locator(".clause-body del")).toContainText("[___]");
  await expect(marginCard).toContainText("$12,000,000");

  // Click source chip -> opens Citation tab with exact resolved line & PDF link
  const chip = marginCard.locator(".source-chip").first();
  await expect(chip).toContainText("Helioform - Series A Term Sheet.pdf");
  await expect(chip).toContainText("p. 1");
  await chip.click();

  await expect(page.locator(".resolved-line-box")).toContainText(
    "Lead Investor will invest $12,000,000 at Initial Closing.",
  );
  await expect(page.locator("mark.quote-hit")).toHaveText(
    "Lead Investor will invest $12,000,000 at Initial Closing.",
  );
  await expect(page.getByRole("link", { name: /Open original PDF \(p\. 1\)/ })).toHaveAttribute(
    "href",
    `/api/download/${SRC_VER}#page=1`,
  );
});

test("Blocking conflicts and custom info appear inline in the margin card next to the unfilled clause", async ({
  page,
}) => {
  const ISSUE_ID = "66666666-6666-6666-6666-666666666666";
  const FACT_ID = "77777777-7777-7777-7777-777777777777";
  const OPT1_SPAN = "88888888-8888-8888-8888-888888888881";
  const OPT2_SPAN = "88888888-8888-8888-8888-888888888882";
  const RUN_ID = "99999999-9999-9999-9999-999999999999";

  const doc = {
    id: DOC,
    matter_id: MID,
    head_version_id: VER,
    original_blob_sha256: "a".repeat(64),
    filename: "SPA.docx",
    mime_type:
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    role: "target_docx",
    created_at: "2026-12-15T00:00:00Z",
    execution_audit: { status: "unknown", summary: "" },
  };

  const resolvePayloads: Array<Record<string, unknown>> = [];
  const runPayloads: Array<Record<string, unknown>> = [];
  let reviewFetches = 0;
  let ledgerFetches = 0;
  const UNRELATED_ANCHOR = "55555555-5555-5555-5555-555555555556";
  const CONV_ANCHOR = "55555555-5555-5555-5555-555555555557";
  const ROLLUP_ANCHOR = "55555555-5555-5555-5555-555555555558";

  await page.route("**/api/**", async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const p = url.pathname;
    const ok = (body: unknown) =>
      route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(body),
      });

    if (p === "/api/me") {
      return ok({
        name: "Lead",
        organization: "Alder",
        organizations: ["Alder"],
        native_editor: true,
        async_ingestion: true,
      });
    }
    if (p === "/api/matters") return ok([{ id: MID, role: "lead" }]);
    if (p.endsWith("/inventory")) {
      return ok({ matter: { name: "Helioform" }, documents: [doc], missing_sources: [] });
    }
    if (p.endsWith("/ledger")) {
      ledgerFetches++;
      return ok({
        matter_id: MID,
        facts: [
          {
            id: FACT_ID,
            matter_id: MID,
            fact_key: "safe:Foxglove Ventures, LLC",
            status: "conflicting",
            display_value: null,
            normalized_value: null,
            unit: "",
            metadata_json: { values: ["250000", "300000"] },
          },
        ],
        issues: [
          {
            id: ISSUE_ID,
            matter_id: MID,
            fact_id: FACT_ID,
            issue_type: "CROSS_DOCUMENT_CONFLICT",
            severity: "BLOCKING",
            state: "OPEN",
            description: "Conflicting SAFE principal for Foxglove Ventures, LLC: 250000 vs 300000",
            resolution_json: {},
            created_at: "2026-12-15T00:00:00Z",
            updated_at: "2026-12-15T00:00:00Z",
          },
        ],
        // Share Term Sheet page 1 SPAN_ID with the conflicting fact to verify unrelated clauses are NOT matched
        evidence_links: [
          {
            fact_id: FACT_ID,
            span_id: SPAN_ID,
            relationship: "SUPPORTS",
            metadata_json: {},
          },
        ],
        family_deltas: [],
      });
    }
    if (p === `/api/issues/${ISSUE_ID}/options`) {
      return ok({
        issue_id: ISSUE_ID,
        fact_key: "safe:Foxglove Ventures, LLC",
        state: "OPEN",
        dependency_fingerprint: "fp-1",
        current_decision: null,
        options: [
          {
            span_id: OPT1_SPAN,
            version_id: SRC_VER,
            filename: "Helioform - Cap Table.xlsx",
            value: "$250,000",
            quote: "Foxglove Ventures, LLC SAFE Principal: $250,000",
            relationship: "SUPPORTS",
            is_target: false,
            eligible: true,
          },
          {
            span_id: "88888888-8888-8888-8888-888888888883",
            version_id: SRC_VER,
            filename: "Helioform - Cap Table.xlsx",
            value: "$250,000",
            quote: "Foxglove Ventures, LLC: $250,000",
            relationship: "SUPPORTS",
            is_target: false,
            eligible: true,
          },
          {
            span_id: OPT2_SPAN,
            version_id: SRC_VER,
            filename: "Foxglove SAFE.pdf",
            value: "$300,000",
            quote: "Purchase Amount: $300,000",
            relationship: "CONTRADICTS",
            is_target: false,
            eligible: true,
          },
        ],
      });
    }
    if (p === `/api/issues/${ISSUE_ID}/resolve` && req.method() === "POST") {
      resolvePayloads.push(req.postDataJSON());
      return ok({
        issue: {
          id: ISSUE_ID,
          state: "RESOLVED",
        },
      });
    }
    if (p.endsWith("/runs") && req.method() === "POST") {
      runPayloads.push(req.postDataJSON());
      return ok({
        run: {
          id: RUN_ID,
          workflow_id: RUN_ID,
          matter_id: MID,
          target_document_id: DOC,
          status: "COMPLETED",
          current_phase: "Done",
          progress_json: {},
          created_at: "2026-12-15T00:00:00Z",
          updated_at: "2026-12-15T00:00:00Z",
        },
      });
    }
    if (p.endsWith("/ingestions") || p.endsWith("/runs") || p.endsWith("/proposals") || p.endsWith("/versions")) {
      return ok([]);
    }
    if (p.endsWith("/review")) {
      reviewFetches++;
      return ok({
        document: doc,
        version: {
          id: VER,
          document_id: DOC,
          version_num: 2,
          blob_sha256: "b".repeat(64),
          created_at: "2026-12-15T00:00:00Z",
          metadata_json: {
            edits: [
              {
                anchor: ROLLUP_ANCHOR,
                result_anchor: ROLLUP_ANCHOR,
                original: "[___________]",
                replacement: "80,000",
                fact: "options_outstanding",
                citations: [
                  { span_id: "10000000-0000-0000-0000-000000000004", verbatim_quote: "0", version: SRC_VER, filename: "Cap Table.xlsx", locator: { kind: "xlsx", sheet: "Summary", cell_ref: "C4" } },
                  { span_id: "10000000-0000-0000-0000-000000000005", verbatim_quote: "0", version: SRC_VER, filename: "Cap Table.xlsx", locator: { kind: "xlsx", sheet: "Summary", cell_ref: "C5" } },
                  { span_id: "10000000-0000-0000-0000-000000000006", verbatim_quote: "0", version: SRC_VER, filename: "Cap Table.xlsx", locator: { kind: "xlsx", sheet: "Summary", cell_ref: "C6" } },
                  { span_id: "10000000-0000-0000-0000-000000000007", verbatim_quote: "0", version: SRC_VER, filename: "Cap Table.xlsx", locator: { kind: "xlsx", sheet: "Summary", cell_ref: "C7" } },
                  { span_id: "10000000-0000-0000-0000-000000000008", verbatim_quote: "15000", version: SRC_VER, filename: "Cap Table.xlsx", locator: { kind: "xlsx", sheet: "Summary", cell_ref: "C8" } },
                  { span_id: "10000000-0000-0000-0000-000000000009", verbatim_quote: "25000", version: SRC_VER, filename: "Cap Table.xlsx", locator: { kind: "xlsx", sheet: "Summary", cell_ref: "C9" } },
                  { span_id: "10000000-0000-0000-0000-000000000010", verbatim_quote: "40000", version: SRC_VER, filename: "Cap Table.xlsx", locator: { kind: "xlsx", sheet: "Summary", cell_ref: "C10" } },
                ],
              },
            ],
          },
        },
        clauses: [
          {
            anchor: {
              id: ROLLUP_ANCHOR,
              document_id: DOC,
              para_id: "11111119",
              section_path: "Section 2.2 / Capitalization",
            },
            accepted_text: "Options to purchase 80,000 shares have been granted.",
            rejected_text: "Options to purchase [___________] shares have been granted.",
            raw_html: "",
            has_agent_revisions: true,
            has_prior_revisions: false,
            cited_span_ids: [],
            linked_issue_ids: [],
            comments: [
              {
                author: "ledger-ai",
                text: `Workbook aggregate only.\nCap Table.xlsx · Summary!C15 =SUM(C4:C14): “80000”`,
              },
            ],
          },
          {
            anchor: {
              id: UNRELATED_ANCHOR,
              document_id: DOC,
              para_id: "11111110",
              section_path: "Section 1.0",
            },
            accepted_text: "The Company hereby designates Series A Preferred Stock.",
            rejected_text: "The Company hereby designates Series [___] Preferred Stock.",
            raw_html: "",
            has_agent_revisions: true,
            has_prior_revisions: false,
            cited_span_ids: [SPAN_ID],
            linked_issue_ids: [],
            comments: [
              {
                author: "ledger-ai",
                text: `Helioform - Series A Term Sheet.pdf · p.1 · native: “Securities: Series A Preferred Stock” [${SPAN_ID}]`,
              },
            ],
          },
          {
            anchor: {
              id: CONV_ANCHOR,
              document_id: DOC,
              para_id: "11111112",
              section_path: "Section 1.3 / Conversion",
            },
            accepted_text:
              "Convertible Securities will convert into shares of Series [____] Preferred Stock.",
            rejected_text:
              "Convertible Securities will convert into shares of Series [____] Preferred Stock.",
            raw_html: "",
            has_agent_revisions: false,
            has_prior_revisions: false,
            cited_span_ids: [SPAN_ID],
            linked_issue_ids: [],
            comments: [
              {
                author: "ledger-ai",
                text: `Agent Open Item · Conversion: Confirm shadow-series terms.\nSAFE - Foxglove Ventures, LLC.pdf · p.1 · native: “payment by Foxglove Ventures, LLC (the “Investor”) of $300,000” [${OPT2_SPAN}]`,
              },
            ],
          },
          {
            anchor: {
              id: ANCHOR_ID,
              document_id: DOC,
              para_id: "11111111",
              section_path:
                "PURCHASE AND SALE OF PREFERRED STOCK. / SALE AND ISSUANCE OF PREFERRED STOCK. / SUBJECT TO THE TERMS AND CONDITIONS OF THIS AGREEMENT EACH PURCHASER AGREES TO PURCHASE A VERY LONG PARAGRAPH THAT SHOULD BE HIDDEN FROM THE HEADING",
            },
            accepted_text:
              "Series A Preferred Stock, $[__] par value per share, at a purchase price of $[__] per share [or, as applicable, a purchase price of $[___] per share with respect to the shares of Series [____] Preferred Stock being issued pursuant to conversion of Convertible Securities].",
            rejected_text:
              "Series [___] Preferred Stock, $[__] par value per share, at a purchase price of $[__] per share [or, as applicable, a purchase price of $[___] per share with respect to the shares of Series [____] Preferred Stock being issued pursuant to conversion of Convertible Securities].",
            raw_html: "",
            has_agent_revisions: true,
            has_prior_revisions: false,
            cited_span_ids: [],
            linked_issue_ids: [],
            comments: [
              {
                author: "ledger-ai",
                text: "Agent Open Item · Issue prices: Confirm round size, Preferred par and shadow-series designation. Reconcile SAFE principal before calculating either price.",
              },
            ],
          },
        ],
        spans: [],
        exhibits: {},
        inventory: {},
      });
    }
    return ok({});
  });

  await page.goto(`/?matter=${MID}`);

  // Verbose section_path segment is trimmed from heading
  const issuePriceClause = page.locator(`[id="${ANCHOR_ID}"]`);
  const heading = issuePriceClause.locator(".clause-section-path");
  await expect(heading).toContainText("PURCHASE AND SALE OF PREFERRED STOCK.");
  await expect(heading).not.toContainText("VERY LONG PARAGRAPH");

  // Unrelated Series A clause sharing Term Sheet page 1 span_id does NOT get the Foxglove blocker
  await expect(page.locator(`[id="${UNRELATED_ANCHOR}"] .inline-blocker`)).toHaveCount(0);

  // Shadow-series-only Conversion clause does NOT get the SAFE principal blocker,
  // and its nested-quote legacy citation parses into a clean source chip
  const convClause = page.locator(`[id="${CONV_ANCHOR}"]`);
  await expect(convClause.locator(".inline-blocker")).toHaveCount(0);
  await expect(convClause.locator(".margin-body")).not.toContainText("· p.1 ·:");
  await expect(convClause.locator(".source-chip")).toContainText("SAFE - Foxglove Ventures, LLC.pdf");

  // Cap Table rollup collapses 4 zero-value cells into a collapsible details summary
  const rollupClause = page.locator(`[id="${ROLLUP_ANCHOR}"]`);
  await expect(rollupClause.locator(".margin-body")).not.toContainText("=SUM(C4:C14)");
  await expect(rollupClause.locator(".margin-more-sources")).toContainText("4 zero-value");
  await expect(rollupClause.locator(".margin-card > .margin-sources > .source-chip")).toHaveCount(3);

  // Blocking SAFE conflict deduplicates duplicate $250,000 options and renders inline ONLY on Issue prices
  const blocker = issuePriceClause.locator(".inline-blocker").first();
  await expect(blocker).toBeVisible();
  await expect(blocker).toContainText("Foxglove Ventures, LLC");
  await expect(blocker.locator(".inline-options .inline-option")).toHaveCount(2);
  await expect(blocker).toContainText("2 mentions");
  await expect(blocker).toContainText("$250,000");
  await expect(blocker).toContainText("$300,000");

  const initialReviewFetches = reviewFetches;
  const initialLedgerFetches = ledgerFetches;

  // Select the second option ($300,000) and apply it inline
  await blocker.getByText("$300,000", { exact: true }).click();
  await blocker.getByRole("button", { name: "Use selected option" }).click();
  await expect.poll(() => resolvePayloads.length).toBe(1);
  expect(resolvePayloads[0]).toMatchObject({
    state: "RESOLVED",
    evidence_span_ids: [OPT2_SPAN],
    dependency_fingerprint: "fp-1",
  });
  // Resolving updates ledger without re-fetching or blanking the document review
  await expect.poll(() => ledgerFetches).toBeGreaterThan(initialLedgerFetches);
  expect(reviewFetches).toBe(initialReviewFetches);

  // Switch to custom value on the blocker and save custom assumption
  await blocker.getByText("Enter custom value").click();
  await blocker.getByRole("textbox", { name: "Custom value" }).fill("$275,000");
  await blocker.getByRole("button", { name: "Save custom value" }).click();
  await expect.poll(() => resolvePayloads.length).toBe(2);
  expect(resolvePayloads[1]).toMatchObject({
    state: "RESOLVED",
    authorize_assumption: true,
    selected_value: "$275,000",
  });
  expect(reviewFetches).toBe(initialReviewFetches);

  // Multi-blank clause renders clear human field names (no chopped mid-sentence fragments)
  const customBox = issuePriceClause.locator(".inline-custom-block").first();
  await expect(customBox.locator(".inline-blank-row")).toHaveCount(4);
  await expect(customBox).toContainText("Preferred Stock par value (per share)");
  await expect(customBox).toContainText("Purchase price per share");
  await expect(customBox).toContainText("Conversion / shadow-series price (per share)");
  await expect(customBox).toContainText("Shadow series designation");
  await expect(customBox).not.toContainText("(the");
  await expect(customBox).not.toContainText("[or, as applicable");

  const firstBlank = customBox.locator(".inline-blank-row").first();
  await firstBlank.getByRole("textbox").fill("$0.0001");
  await customBox.getByRole("button", { name: "Send instruction" }).click();
  await expect.poll(() => runPayloads.length).toBe(1);
  expect(runPayloads[0]).toMatchObject({
    mode: "draft_only",
    target_document_id: DOC,
  });
  expect(String(runPayloads[0].instruction)).toContain("Issue prices");
  expect(String(runPayloads[0].instruction)).toContain("Preferred Stock par value");
  expect(String(runPayloads[0].instruction)).toContain("$0.0001");
  await expect(customBox).toContainText("Sent for drafting");
  await expect(page.locator(".drawer")).toHaveCount(0);
});
