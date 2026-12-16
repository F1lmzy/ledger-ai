import { test, expect } from "@playwright/test";
import { join, resolve } from "node:path";

const DATA_ROOM = process.env.DATA_ROOM_DIR || "/nonexistent/data-room";

test("review a cited redline, resolve a conflict, follow the run and open a branch", async ({
  page,
}) => {
  let decision = {};
  let uploaded = false;
  const draft = {
    id: "draft",
    head_version_id: "v1",
    filename: "Agreement.docx",
    role: "target_docx",
    execution_audit: { status: "not_applicable" },
  };
  const source = {
    ...draft,
    id: "source",
    head_version_id: "v2",
    filename: "Terms.pdf",
    role: "source_pdf",
  };
  const issue = {
    id: "i",
    state: "OPEN",
    severity: "BLOCKING",
    description: "Confirm closing window",
    issue_type: "CROSS_DOCUMENT_CONFLICT",
    resolution_json: {},
  };
  const run = { id: "r", status: "COMPLETED" };
  await page.route("**/office/**", (r) =>
    r.fulfill({
      contentType: "text/javascript",
      body: `window.DocsAPI={DocEditor:class {
 constructor(id,cfg){
   document.getElementById(id).textContent=cfg.token;
   cfg.events.onDocumentReady();
 }
 destroyEditor(){}
 }}`,
    }),
  );
  await page.route("/api/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.slice(5);
    const send = (json: unknown) => route.fulfill({ json });
    switch (path) {
      case "me":
        return send({ name: "Lead", organizations: ["Firm"], native_editor: true });
      case "matters":
        return send({ matter: { id: "m" } });
      case "matters/m/inventory":
        return send({
          matter: { name: "Series A" },
          documents: uploaded ? [draft, source] : [],
          missing_sources: [],
        });
      case "matters/m/upload-url":
        return send({
          upload_url: "/api/put",
          storage_uri: "file://demo",
          required_headers: {},
        });
      case "put":
        return route.fulfill({ status: 204 });
      case "matters/m/documents":
        expect(req.postDataJSON().sha256).toHaveLength(64);
        uploaded = true;
        return send({ document: draft });
      case "matters/m/ledger":
        return send({
          issues: [issue],
          facts: [{
            id: "closing",
            fact_key: "additional_closing_days",
            status: "conflicting",
            normalized_value: null,
            metadata_json: { values: ["90", "120"] },
          }],
          evidence_links: [],
          family_deltas: [],
        });
      case "documents/source/versions/v2/review":
        return send({
          document: source,
          version: { id: "v2", document_id: "source", version_num: 1 },
          clauses: [],
        });
      case "documents/draft/versions/v1/review":
        return send({
          document: draft,
          version: { id: "v1", document_id: "draft", version_num: 1 },
          clauses: [
            {
              anchor: { id: "a" },
              rejected_text: "90 days",
              accepted_text: "120 days",
              cited_span_ids: ["s"],
              linked_issue_ids: ["i"],
              comments: [],
            },
          ],
        });
      case "sources/v1/spans/s":
        return send({
          filename: "Terms.pdf",
          span: {
            text: "120 days",
            kind: "pdf_native_text",
            locator: {
              kind: "pdf",
              page: 1,
              bboxes: [
                { page: 1, x0: 24, y0: 24, x1: 88, y1: 46, page_height: 792 },
              ],
            },
          },
          source_download_url: "/api/pdf",
        });
      case "pdf":
        return route.fulfill({
          path: resolve(join(DATA_ROOM, "Helioform - Series A Term Sheet.pdf")),
          contentType: "application/pdf",
        });
      case "issues/i/resolve":
        decision = req.postDataJSON();
        issue.state = "RESOLVED";
        return send({ issue });
      case "matters/m/runs":
        return send({ run: { ...run, status: "QUEUED" } });
      case "runs/r":
        return send({ run });
      case "runs/r/events":
        return route.fulfill({
          contentType: "text/event-stream",
          body: 'id: 1\nevent: run.completed\ndata: {"id":1,"event_type":"run.completed","redacted_payload_json":{}}\n\n',
        });
      case "editor/config":
        if (req.postDataJSON().document_id === "source") {
          expect(req.postDataJSON()).toEqual({
            document_id: "source",
            version_id: "v2",
            mode: "view",
          });
          return route.fulfill({ status: 503 });
        }
        expect(req.postDataJSON()).toEqual({
          document_id: "draft",
          version_id: "v1",
          mode: "edit",
        });
        return send({
          config: {},
          token: "Signed branch",
          document_server_url: "/office",
        });
      default:
        return route.abort();
    }
  });
  await page.goto("/");
  await page.getByLabel("Matter name").fill("Series A");
  await page.getByText("Create matter").click();
  await expect(page.getByText("Series A")).toBeVisible();
  await page
    .locator("input[type=file]")
    .first()
    .setInputFiles({
      name: draft.filename,
      mimeType: "application/octet-stream",
      buffer: Buffer.from("test"),
    });
  await expect(page.locator("del")).toHaveText("90 days");
  await page.getByRole("button", { name: "Integrity" }).click();
  await expect(page.getByText("90 vs 120")).toBeVisible();
  await page.getByText("[1]").click();
  const canvas = page.locator("canvas[data-rendered=true]");
  await expect(canvas).toBeVisible();
  expect(
    await canvas.evaluate((c) => {
      const [r, , b] = (c as HTMLCanvasElement)
        .getContext("2d")!
        .getImageData(60, 60, 1, 1).data;
      return r - b;
    }),
  ).toBeGreaterThan(40);
  await page.getByText("Issue 1 →").click();
  await page.getByLabel("Resolution note").fill("Confirmed");
  await page.getByText("Save decision").click();
  await expect(page.getByText("RESOLVED", { exact: true })).toBeVisible();
  expect(decision).toMatchObject({
    state: "RESOLVED",
    resolution_note: "Confirmed",
  });
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText("run.completed")).toBeVisible();
  await page.getByRole("button", { name: "Edit in ONLYOFFICE" }).click();
  await expect(page.getByText("Signed branch")).toBeVisible();
  await expect(page.getByText("Opening ONLYOFFICE…")).toBeHidden();
  await page.getByText("Back to review").click();
  await expect(page.locator("ins")).toHaveText("120 days");

  await page.getByLabel("Document", { exact: true }).selectOption("source");
  await page.getByRole("button", { name: "View in ONLYOFFICE" }).click();
  await expect(page.getByRole("alert")).toContainText("ONLYOFFICE unavailable");
  await page.getByText("Return to review").click();
  await expect(page.getByLabel("Document", { exact: true })).toHaveValue("source");
  await page.route("/api/me", (r) =>
    r.fulfill({ json: { name: "Viewer", organizations: ["Firm"], native_editor: false } }),
  );
  await page.reload();
  await expect(page.getByText(/Viewer ·/)).toBeVisible();
  await expect(page.getByRole("button", { name: /in ONLYOFFICE/ })).toHaveCount(0);
});

test("accepts more uploads while a scanned PDF is processing", async ({
  page,
}) => {
  let finishScan!: () => void;
  const scan = new Promise<void>((resolve) => (finishScan = resolve));
  const base = "/api/matters/m";
  await page.route(base + "/inventory", (route) =>
    route.fulfill({
      json: { matter: { name: "OCR" }, documents: [], missing_sources: [] },
    }),
  );
  await page.route(base + "/ledger", (route) =>
    route.fulfill({
      json: { issues: [], facts: [], evidence_links: [], family_deltas: [] },
    }),
  );
  await page.route(base + "/upload-url", (route) =>
    route.fulfill({ json: { upload_url: "/api/put", required_headers: {} } }),
  );
  await page.route("/api/put", (route) => route.fulfill({ status: 204 }));
  await page.route(base + "/documents", async (route) => {
    if (route.request().postDataJSON().filename === "scan.pdf") {
      await scan;
      return route.fulfill({ json: { document: { id: "scan" } } });
    }
    return route.fulfill({ status: 422, json: { detail: "Invalid PDF" } });
  });

  await page.goto("/?matter=m");
  const sources = page.locator("input[multiple]");
  const pdf = (name: string) => ({
    name,
    mimeType: "application/pdf",
    buffer: Buffer.from(name),
  });
  const processing = page.waitForRequest("**/matters/m/documents");
  await sources.setInputFiles(pdf("scan.pdf"));
  await processing;
  await expect(page.getByText("Add draft")).toBeEnabled();
  await expect(page.getByText("Add sources")).toBeEnabled();
  await sources.setInputFiles(pdf("bad.pdf"));
  await expect(page.getByRole("alert")).toContainText("bad.pdf");
  await expect(page.getByRole("status")).toContainText("scan.pdf");
  await expect(page.getByLabel("Run mode")).toBeDisabled();
  finishScan();
  await expect(page.getByRole("status")).toHaveCount(0);
  await expect(page.getByLabel("Run mode")).toBeEnabled();
});

test("real API: ingest a draft and audit it", async ({ page }) => {
  test.skip(!process.env.REAL_API, "Start the API and set REAL_API=1");
  await page.goto("/");
  await page.getByLabel("Matter name").fill("Local audit");
  await page.getByText("Create matter").click();
  await expect(page.getByText("Local audit")).toBeVisible();
  await page
    .locator("input[type=file]")
    .first()
    .setInputFiles(
      resolve(
        join(
          DATA_ROOM,
          "Helioform - Series A Preferred Stock Purchase Agreement (draft).docx",
        ),
      ),
    );
  await expect(page.locator(".paper")).toBeVisible({ timeout: 15000 });
  await page.getByLabel("Run mode").selectOption("audit_only");
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await expect(page.getByText("run.completed")).toBeVisible();
});
