/**
 * Frozen Hour-1 TypeScript contracts for ledger-ai.
 * Shared by Agent 1 (infra/cloudflare Worker + DO) and Agent 6 (frontend React UI).
 * Keep in sync with packages/contracts/{enums,domain,api,tools}.py.
 */

export type UUID = string;
export type SHA256 = string;
export type ISODateTime = string;

export type DocumentRole =
  | "target_docx"
  | "target_xlsx"
  | "source_pdf"
  | "source_docx"
  | "source_xlsx"
  | "export_pdf"
  | "export_docx"
  | "other";

export type SpanKind =
  | "pdf_native_text"
  | "pdf_ocr_text"
  | "pdf_ocr_table"
  | "docx_paragraph"
  | "docx_table_cell"
  | "docx_comment"
  | "docx_revision"
  | "xlsx_cell"
  | "xlsx_range";

export type ExtractionMode =
  | "native"
  | "granite_docling_ocr"
  | "ooxml_lxml"
  | "xlsx_calc_uno"
  | "replay";

export type FactStatus =
  | "verified"
  | "calculated"
  | "conflicting"
  | "missing"
  | "assumption"
  | "execution_defect"
  | "out_of_scope";

export type EvidenceRelationship =
  | "SUPPORTS"
  | "CONTRADICTS"
  | "DEPENDS_ON"
  | "USED_IN";

export type IssueSeverity = "BLOCKING" | "WARNING" | "INFO";
export type IssueState = "OPEN" | "RESOLVED" | "DISMISSED" | "DEFERRED";

export type IssueType =
  | "CROSS_DOCUMENT_CONFLICT"
  | "PROTECTED_REVISION"
  | "EXECUTION_DEFECT"
  | "SOURCE_MISSING"
  | "OPEN_ITEM"
  | "CASCADE_WARNING"
  | "ROW_RECONCILIATION_MISMATCH"
  | "FORMULA_ERROR"
  | "QUOTE_MISMATCH"
  | "PROMPT_INJECTION_BLOCKED";

export type EditStatus = "PENDING" | "COMMITTED" | "REJECTED" | "CONFLICT";
export type RunStatus =
  | "QUEUED"
  | "RUNNING"
  | "PAUSED"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED";

export type ExportFormat = "pdf" | "docx";
export type EvalCaseStatus = "PASS" | "FAIL" | "BLOCKED" | "SKIPPED";

export type ExecutionAuditStatus =
  | "fully_executed"
  | "partially_executed"
  | "unexecuted"
  | "blank_form_exhibit"
  | "not_applicable";

export type EventType =
  | "run.started"
  | "run.phase_changed"
  | "document.ingested"
  | "ocr.page_processed"
  | "ledger.updated"
  | "issue.logged"
  | "issue.resolved"
  | "edit.proposed"
  | "edit.rejected"
  | "edit.committed"
  | "edit.conflict"
  | "run.completed"
  | "run.failed";

export interface GridBoundingBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export interface PdfBoundingBox {
  page: number;
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  page_width: number;
  page_height: number;
  rotation: 0 | 90 | 180 | 270;
  grid_bbox?: GridBoundingBox | null;
}

export interface PdfSpanLocator {
  kind: "pdf";
  page: number;
  char_start?: number | null;
  char_end?: number | null;
  bboxes: PdfBoundingBox[];
  doclang_tag?: string | null;
  crop_blob_sha256?: SHA256 | null;
}

export interface DocxSpanLocator {
  kind: "docx";
  part: string;
  para_id: string;
  section_path: string;
  run_start?: number | null;
  run_end?: number | null;
  revision_id?: string | null;
  revision_author?: string | null;
  comment_id?: string | null;
}

export interface XlsxSpanLocator {
  kind: "xlsx";
  sheet: string;
  cell_ref: string;
  formula?: string | null;
  number_format?: string | null;
  cached_value?: string | null;
}

export type SpanLocator = PdfSpanLocator | DocxSpanLocator | XlsxSpanLocator;

export interface ExecutionAudit {
  status: ExecutionAuditStatus;
  has_company_signature?: boolean | null;
  has_counterparty_signature?: boolean | null;
  unfilled_brackets: string[];
  is_blank_form_exhibit: boolean;
  signature_pages: number[];
  notes?: string | null;
}

export interface Matter {
  id: UUID;
  name: string;
  metadata_json: Record<string, unknown>;
  created_at: ISODateTime;
}

export interface DocumentRecord {
  id: UUID;
  matter_id: UUID;
  filename: string;
  mime_type: string;
  role: DocumentRole;
  family_id?: string | null;
  original_blob_sha256: SHA256;
  head_version_id?: UUID | null;
  execution_audit: ExecutionAudit;
  created_at: ISODateTime;
}

export interface DocumentVersion {
  id: UUID;
  document_id: UUID;
  parent_version_id?: UUID | null;
  blob_sha256: SHA256;
  version_num: number;
  op_batch_id?: string | null;
  metadata_json: Record<string, unknown>;
  created_at: ISODateTime;
}

export interface SourceSpan {
  id: UUID;
  version_id: UUID;
  kind: SpanKind;
  text: string;
  text_hash: SHA256;
  locator: SpanLocator;
  extraction_mode: ExtractionMode;
  confidence?: number | null;
  verified_against_image: boolean;
  created_at?: ISODateTime | null;
}

export interface AnchorContextFingerprint {
  prev_para_sha256?: SHA256 | null;
  next_para_sha256?: SHA256 | null;
  heading_path: string[];
  defined_terms_introduced: string[];
  has_prior_revisions: boolean;
  prior_authors: string[];
}

export interface ClauseAnchor {
  id: UUID;
  document_id: UUID;
  part: string;
  para_id: string;
  section_path: string;
  text_sha256: SHA256;
  context: AnchorContextFingerprint;
  created_at?: ISODateTime | null;
}

export interface DealFact {
  id: UUID;
  matter_id: UUID;
  fact_key: string;
  normalized_value?: unknown;
  display_value?: string | null;
  unit?: string | null;
  status: FactStatus;
  as_of?: ISODateTime | null;
  metadata_json: Record<string, unknown>;
  created_at?: ISODateTime | null;
  updated_at?: ISODateTime | null;
}

export interface EvidenceLink {
  fact_id: UUID;
  span_id: UUID;
  relationship: EvidenceRelationship;
  metadata_json: Record<string, unknown>;
  created_at?: ISODateTime | null;
}

export interface LedgerIssue {
  id: UUID;
  matter_id: UUID;
  issue_type: IssueType;
  severity: IssueSeverity;
  state: IssueState;
  anchor_id?: UUID | null;
  fact_id?: UUID | null;
  description: string;
  resolution_json: Record<string, unknown>;
  created_at?: ISODateTime | null;
  updated_at?: ISODateTime | null;
}

export interface WorkflowRun {
  id: UUID;
  matter_id: UUID;
  target_document_id?: UUID | null;
  workflow_id: string;
  status: RunStatus;
  current_phase?: string | null;
  progress_json: Record<string, unknown>;
  error_message?: string | null;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface RunEvent {
  id: number;
  workflow_id: string;
  event_type: EventType;
  redacted_payload_json: Record<string, unknown>;
  created_at: ISODateTime;
}

export interface FamilyDeltaRow {
  document_id: UUID;
  filename: string;
  fields: Record<string, unknown>;
  execution_audit: ExecutionAudit;
  differs_from_baseline: string[];
}

export interface FamilyDeltaTable {
  family_id: string;
  matter_id: UUID;
  template_label: string;
  similarity_threshold: number;
  baseline_fields: Record<string, unknown>;
  rows: FamilyDeltaRow[];
}

export interface ConversionLossItem {
  category: string;
  severity: IssueSeverity;
  page?: number | null;
  description: string;
}

export interface ConversionReport {
  source_blob_sha256: SHA256;
  output_blob_sha256: SHA256;
  source_format: string;
  target_format: string;
  engine: string;
  page_count?: number | null;
  ocr_pages: number[];
  losses: ConversionLossItem[];
  warnings: string[];
  created_at: ISODateTime;
}

// REST API DTOs (SPEC Section 6.3)

export interface CreateMatterRequest {
  name: string;
  metadata_json?: Record<string, unknown>;
}

export interface MatterResponse {
  matter: Matter;
}

export interface PresignedUploadRequest {
  filename: string;
  content_type?: string;
  byte_size: number;
  sha256?: SHA256 | null;
  role: DocumentRole;
}

export interface PresignedUploadResponse {
  upload_url: string;
  object_key: string;
  storage_uri: string;
  expires_at: ISODateTime;
  required_headers: Record<string, string>;
}

export interface RegisterUploadedDocumentRequest {
  filename: string;
  mime_type?: string;
  role: DocumentRole;
  storage_uri: string;
  sha256: SHA256;
  byte_size: number;
}

export interface UploadDocumentResponse {
  document: DocumentRecord;
  version: DocumentVersion;
  spans_indexed: number;
}

export interface MatterInventoryResponse {
  matter: Matter;
  documents: DocumentRecord[];
  family_deltas: FamilyDeltaTable[];
  missing_sources: string[];
}

export interface StartRunRequest {
  instruction?: string | null;
  target_document_id: UUID;
  authorized_assumptions?: Record<string, unknown>;
  mode?: "full" | "audit_only" | "draft_only";
}

export interface RunResponse {
  run: WorkflowRun;
}

export interface ClauseReviewItem {
  anchor: ClauseAnchor;
  accepted_text: string;
  rejected_text: string;
  raw_html?: string | null;
  has_agent_revisions: boolean;
  has_prior_revisions: boolean;
  comments: Record<string, unknown>[];
  linked_issue_ids: UUID[];
  cited_span_ids: UUID[];
}

export interface DocumentReviewResponse {
  document: DocumentRecord;
  version: DocumentVersion;
  clauses: ClauseReviewItem[];
  approved_fill_anchors?: string[];
  edit_dependencies?: string | null;
  download_url?: string | null;
}

export interface SpanDetailResponse {
  span: SourceSpan;
  document_id: UUID;
  filename: string;
  source_download_url?: string | null;
  crop_image_url?: string | null;
}

export interface MatterLedgerResponse {
  matter_id: UUID;
  facts: DealFact[];
  evidence_links: EvidenceLink[];
  issues: LedgerIssue[];
  family_deltas: FamilyDeltaTable[];
}

export interface ResolveIssueRequest {
  state?: IssueState;
  resolution_note: string;
  selected_value?: unknown;
  evidence_span_ids?: UUID[];
  authorize_assumption?: boolean;
  expected_state?: IssueState | null;
  expected_decision_id?: UUID | null;
  dependency_fingerprint?: string | null;
  resolved_by?: string;
}

export interface ResolveIssueResponse {
  issue: LedgerIssue;
  decision?: Record<string, unknown> | null;
}

export interface EditorConfigRequest {
  document_id: UUID;
  version_id?: UUID | null;
  mode?: "edit" | "view";
  user_id?: string;
  user_name?: string;
}

export interface EditorConfigResponse {
  document_server_url: string;
  config: Record<string, unknown>;
  token: string;
}

export interface ExportDocumentRequest {
  version_id?: UUID | null;
  target_format: ExportFormat;
}

export interface ExportDocumentResponse {
  export_document_id: UUID;
  blob_sha256: SHA256;
  download_url: string;
  target_format: ExportFormat;
  conversion_report?: ConversionReport | null;
}

export interface EvalCaseResult {
  case_id: string;
  name: string;
  status: EvalCaseStatus;
  duration_ms: number;
  summary: string;
  details: Record<string, unknown>;
}

export interface EvalReport {
  mode: "offline" | "live";
  generated_at: ISODateTime;
  git_sha?: string | null;
  total_cases: number;
  passed: number;
  failed: number;
  blocked: number;
  skipped: number;
  cases: EvalCaseResult[];
}
