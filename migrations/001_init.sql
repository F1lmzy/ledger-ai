-- ledger-ai Frozen Hour-1 Schema (migrations/001_init.sql)
-- Target: PostgreSQL 16 + pg_trgm + pgvector
-- Compatible with local Docker PostgreSQL and Managed Postgres via Cloudflare Hyperdrive.

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS vector;

-- 1. Matters
CREATE TABLE IF NOT EXISTS matters (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 2. Immutable content-addressed blobs (r2:// on Cloudflare, file:// locally)
CREATE TABLE IF NOT EXISTS blobs (
    sha256 TEXT PRIMARY KEY CHECK (sha256 ~ '^[a-f0-9]{64}$'),
    storage_uri TEXT NOT NULL CHECK (storage_uri ~ '^(r2|file)://.+'),
    byte_size BIGINT NOT NULL CHECK (byte_size >= 0),
    content_type TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 3. Documents
CREATE TABLE IF NOT EXISTS documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    matter_id UUID NOT NULL REFERENCES matters(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    role TEXT NOT NULL CHECK (
        role IN (
            'target_docx',
            'target_xlsx',
            'source_pdf',
            'source_docx',
            'source_xlsx',
            'export_pdf',
            'export_docx',
            'other'
        )
    ),
    family_id TEXT,
    original_blob_sha256 TEXT NOT NULL REFERENCES blobs(sha256),
    head_version_id UUID,
    execution_audit_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_documents_matter_id ON documents (matter_id);
CREATE INDEX IF NOT EXISTS idx_documents_matter_family ON documents (matter_id, family_id) WHERE family_id IS NOT NULL;

-- 4. Immutable document versions
CREATE TABLE IF NOT EXISTS document_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    parent_version_id UUID REFERENCES document_versions(id) ON DELETE RESTRICT,
    blob_sha256 TEXT NOT NULL REFERENCES blobs(sha256),
    version_num INTEGER NOT NULL CHECK (version_num >= 1),
    op_batch_id TEXT,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_id, version_num)
);

CREATE INDEX IF NOT EXISTS idx_document_versions_doc_id ON document_versions (document_id, version_num DESC);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'fk_documents_head_version'
    ) THEN
        ALTER TABLE documents
            ADD CONSTRAINT fk_documents_head_version
            FOREIGN KEY (head_version_id)
            REFERENCES document_versions(id)
            DEFERRABLE INITIALLY DEFERRED;
    END IF;
END $$;

-- 5. Indexed source evidence spans (with pg_trgm GIN index + optional pgvector embedding)
CREATE TABLE IF NOT EXISTS source_spans (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    version_id UUID NOT NULL REFERENCES document_versions(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (
        kind IN (
            'pdf_native_text',
            'pdf_ocr_text',
            'pdf_ocr_table',
            'docx_paragraph',
            'docx_table_cell',
            'docx_comment',
            'docx_revision',
            'xlsx_cell',
            'xlsx_range'
        )
    ),
    text TEXT NOT NULL,
    text_hash TEXT NOT NULL CHECK (text_hash ~ '^[a-f0-9]{64}$'),
    locator_json JSONB NOT NULL,
    extraction_mode TEXT NOT NULL CHECK (
        extraction_mode IN (
            'native',
            'granite_docling_ocr',
            'ooxml_lxml',
            'xlsx_calc_uno',
            'replay'
        )
    ),
    confidence DOUBLE PRECISION CHECK (confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)),
    verified_against_image BOOLEAN NOT NULL DEFAULT FALSE,
    embedding vector(1536),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_source_spans_version_id ON source_spans (version_id);
CREATE INDEX IF NOT EXISTS idx_source_spans_text_hash ON source_spans (text_hash);
CREATE INDEX IF NOT EXISTS idx_source_spans_text_trgm ON source_spans USING GIN (text gin_trgm_ops);

-- 6. Stable DOCX clause anchors (w14:paraId + semantic context fingerprint)
CREATE TABLE IF NOT EXISTS clause_anchors (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    part TEXT NOT NULL DEFAULT 'word/document.xml',
    para_id TEXT NOT NULL,
    section_path TEXT NOT NULL DEFAULT '',
    text_sha256 TEXT NOT NULL CHECK (text_sha256 ~ '^[a-f0-9]{64}$'),
    context_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (document_id, part, para_id)
);

CREATE INDEX IF NOT EXISTS idx_clause_anchors_doc_section ON clause_anchors (document_id, section_path);

-- 7. Deal Integrity Ledger: extracted & calculated deal facts
CREATE TABLE IF NOT EXISTS deal_facts (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    matter_id UUID NOT NULL REFERENCES matters(id) ON DELETE CASCADE,
    fact_key TEXT NOT NULL,
    normalized_value JSONB,
    display_value TEXT,
    unit TEXT,
    status TEXT NOT NULL CHECK (
        status IN (
            'verified',
            'calculated',
            'conflicting',
            'missing',
            'assumption',
            'execution_defect',
            'out_of_scope'
        )
    ),
    as_of TIMESTAMPTZ,
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_deal_facts_matter_key ON deal_facts (matter_id, fact_key);
CREATE INDEX IF NOT EXISTS idx_deal_facts_matter_status ON deal_facts (matter_id, status);

-- 8. Evidence lineage linking facts to immutable source spans
CREATE TABLE IF NOT EXISTS evidence_links (
    fact_id UUID NOT NULL REFERENCES deal_facts(id) ON DELETE CASCADE,
    span_id UUID NOT NULL REFERENCES source_spans(id) ON DELETE CASCADE,
    relationship TEXT NOT NULL CHECK (
        relationship IN ('SUPPORTS', 'CONTRADICTS', 'DEPENDS_ON', 'USED_IN')
    ),
    metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (fact_id, span_id, relationship)
);

CREATE INDEX IF NOT EXISTS idx_evidence_links_span_id ON evidence_links (span_id);

-- 9. Deal Integrity Ledger issues (conflicts, execution defects, open items, cascades)
CREATE TABLE IF NOT EXISTS ledger_issues (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    matter_id UUID NOT NULL REFERENCES matters(id) ON DELETE CASCADE,
    issue_type TEXT NOT NULL CHECK (
        issue_type IN (
            'CROSS_DOCUMENT_CONFLICT',
            'PROTECTED_REVISION',
            'EXECUTION_DEFECT',
            'SOURCE_MISSING',
            'OPEN_ITEM',
            'CASCADE_WARNING',
            'ROW_RECONCILIATION_MISMATCH',
            'FORMULA_ERROR',
            'QUOTE_MISMATCH',
            'PROMPT_INJECTION_BLOCKED'
        )
    ),
    severity TEXT NOT NULL CHECK (severity IN ('BLOCKING', 'WARNING', 'INFO')),
    state TEXT NOT NULL DEFAULT 'OPEN' CHECK (state IN ('OPEN', 'RESOLVED', 'DISMISSED', 'DEFERRED')),
    anchor_id UUID REFERENCES clause_anchors(id) ON DELETE SET NULL,
    fact_id UUID REFERENCES deal_facts(id) ON DELETE SET NULL,
    description TEXT NOT NULL,
    resolution_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ledger_issues_matter_state ON ledger_issues (matter_id, state, severity);
CREATE INDEX IF NOT EXISTS idx_ledger_issues_anchor_id ON ledger_issues (anchor_id) WHERE anchor_id IS NOT NULL;

-- 10. Idempotent edit ledger (crash-safe SIGKILL recovery + OCC audit trail)
CREATE TABLE IF NOT EXISTS edit_ledger (
    idempotency_key TEXT PRIMARY KEY CHECK (idempotency_key ~ '^[a-f0-9]{64}$'),
    workflow_id TEXT NOT NULL,
    document_id UUID NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    base_version_id UUID REFERENCES document_versions(id) ON DELETE RESTRICT,
    result_version_id UUID REFERENCES document_versions(id) ON DELETE RESTRICT,
    anchor_id UUID REFERENCES clause_anchors(id) ON DELETE SET NULL,
    payload_hash TEXT NOT NULL CHECK (payload_hash ~ '^[a-f0-9]{64}$'),
    status TEXT NOT NULL CHECK (status IN ('PENDING', 'COMMITTED', 'REJECTED', 'CONFLICT')),
    error_code TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_edit_ledger_workflow ON edit_ledger (workflow_id, created_at);
CREATE INDEX IF NOT EXISTS idx_edit_ledger_doc_base ON edit_ledger (document_id, base_version_id);

-- 11. Durable workflow run tracking (Cloudflare Workflows / Temporal)
CREATE TABLE IF NOT EXISTS workflow_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    matter_id UUID NOT NULL REFERENCES matters(id) ON DELETE CASCADE,
    target_document_id UUID REFERENCES documents(id) ON DELETE SET NULL,
    workflow_id TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'QUEUED' CHECK (
        status IN ('QUEUED', 'RUNNING', 'PAUSED', 'COMPLETED', 'FAILED', 'CANCELLED')
    ),
    current_phase TEXT,
    progress_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    error_message TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_workflow_runs_matter ON workflow_runs (matter_id, created_at DESC);

-- 12. Append-only run event stream (feeds SSE Last-Event-ID replay)
CREATE TABLE IF NOT EXISTS run_events (
    id BIGSERIAL PRIMARY KEY,
    workflow_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    redacted_payload_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_run_events_workflow_id ON run_events (workflow_id, id);

COMMIT;
