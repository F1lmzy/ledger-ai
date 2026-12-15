import { expect, test } from "@playwright/test";

const MID = "11111111-1111-1111-1111-111111111111";
const DOC = "22222222-2222-2222-2222-222222222222";
const VER = "33333333-3333-3333-3333-333333333333";
const SRC_VER = "44444444-4444-4444-4444-444444444444";
const SPAN_ID = "9e8abc3b-4863-5bf1-b855-49842ae37f9d";
const ANCHOR_ID = "55555555-5555-5555-5555-555555555555";

test("Margin comments hide raw UUIDs, point to edited clause, and open exact PDF line", async ({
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
  // Margin card renders on the right with connector arrow and NO raw UUID
  const marginCard = page.locator(".margin-card").first();
  await expect(marginCard).toBeVisible();
  await expect(marginCard.locator(".margin-arrow")).toBeAttached();
  await expect(marginCard).not.toContainText(SPAN_ID);
  await expect(marginCard).toContainText("Filled from source");
  await expect(marginCard).toContainText("[___]");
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
