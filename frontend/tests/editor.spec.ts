import { expect, test } from "@playwright/test";

const MATTER_ID = "11111111-1111-1111-1111-111111111111";
const DOC_ID = "22222222-2222-2222-2222-222222222222";
const VER_ID = "33333333-3333-3333-3333-333333333333";

function mockWorkbench(page: import("@playwright/test").Page) {
  const doc = {
    id: DOC_ID,
    matter_id: MATTER_ID,
    head_version_id: VER_ID,
    original_blob_sha256: "a".repeat(64),
    filename: "SPA.docx",
    mime_type:
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    role: "target_docx",
    created_at: "2026-12-15T00:00:00Z",
    execution_audit: { status: "unknown", summary: "" },
  };
  return page.route("**/api/**", async (route) => {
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
    if (p === "/api/matters") {
      return ok([{ id: MATTER_ID, role: "lead" }]);
    }
    if (p.endsWith("/inventory")) {
      return ok({
        matter: { name: "Editor DOM Test" },
        documents: [doc],
        missing_sources: [],
      });
    }
    if (p.endsWith("/ingestions") || p.endsWith("/runs") || p.endsWith("/proposals") || p.endsWith("/versions")) {
      return ok([]);
    }
    if (p.endsWith("/ledger")) {
      return ok({
        matter_id: MATTER_ID,
        facts: [],
        issues: [],
        evidence_links: [],
        family_deltas: [],
      });
    }
    if (p.endsWith("/review")) {
      return ok({
        document: doc,
        version: {
          id: VER_ID,
          document_id: DOC_ID,
          version_num: 1,
          blob_sha256: "a".repeat(64),
          created_at: "2026-12-15T00:00:00Z",
          metadata_json: {},
        },
        clauses: [],
        spans: [],
        exhibits: {},
        inventory: {},
      });
    }
    if (p === "/api/editor/config") {
      return ok({
        config: { document: { title: "SPA.docx" } },
        document_server_url: "https://office.invalid",
        token: "signed",
      });
    }
    return ok({});
  });
}

test("ONLYOFFICE DOM replacement does not blank page on ready, error, or close", async ({
  page,
}) => {
  await mockWorkbench(page);
  await page.route("https://office.invalid/**", (route) =>
    route.fulfill({
      status: 200,
      contentType: "application/javascript",
      body: `window.DocsAPI = {
        DocEditor: function(id, cfg) {
          var el = document.getElementById(id);
          var iframe = document.createElement("iframe");
          iframe.setAttribute("data-testid", "onlyoffice-frame");
          el.parentNode.replaceChild(iframe, el);
          window.__officeEvents = cfg.events;
          return { destroyEditor: function() { iframe.remove(); } };
        }
      };`,
    }),
  );

  const pageErrors: string[] = [];
  page.on("pageerror", (e) => pageErrors.push(String(e)));

  await page.goto(`/?matter=${MATTER_ID}`);
  await page.getByRole("button", { name: "Edit in ONLYOFFICE" }).click();
  await expect(page.getByTestId("onlyoffice-frame")).toBeVisible();

  // Trigger onDocumentReady: previously crashed React 19 reconciling replaced #office node
  await page.evaluate(() => (window as any).__officeEvents.onDocumentReady());
  await expect(page.getByText("Opening ONLYOFFICE…")).toHaveCount(0);
  await expect(page.getByTestId("onlyoffice-frame")).toBeVisible();

  // Trigger onError: previously threw NotFoundError on insertBefore(errorDiv, officeDiv)
  await page.evaluate(() =>
    (window as any).__officeEvents.onError({
      data: { errorDescription: "Download failed" },
    }),
  );
  await expect(page.getByRole("alert")).toContainText("Download failed");

  // Unmount cleanly via Back to review
  await page.getByRole("button", { name: "Back to review" }).click();
  await expect(
    page.getByRole("button", { name: "Edit in ONLYOFFICE" }),
  ).toBeVisible();
  expect(pageErrors).toEqual([]);
});
