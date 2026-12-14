BEGIN;
-- The revision covers canonical heads, projections and human decisions together.
CREATE TABLE IF NOT EXISTS workspaces (
    matter_id uuid PRIMARY KEY REFERENCES matters,
    revision bigint NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now(),
    ledger bytea NOT NULL,
    audit_ids uuid[] NOT NULL,
    issue_ids uuid[] NOT NULL,
    reviews jsonb NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS version_indexes (
    version_id uuid PRIMARY KEY REFERENCES document_versions,
    projection bytea NOT NULL
);
ALTER TABLE version_indexes ADD COLUMN IF NOT EXISTS summary bytea;
CREATE TABLE IF NOT EXISTS upload_tickets (
    token uuid PRIMARY KEY,
    matter_id uuid NOT NULL REFERENCES matters,
    uri text NOT NULL,
    expires timestamptz NOT NULL,
    spec jsonb NOT NULL,
    digest text,
    result uuid REFERENCES document_versions
);
CREATE TABLE IF NOT EXISTS editor_sessions (
    key text PRIMARY KEY,
    base uuid NOT NULL REFERENCES document_versions,
    mode text NOT NULL,
    author text NOT NULL,
    status int NOT NULL DEFAULT 0,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS run_snapshots (
    run_id uuid PRIMARY KEY REFERENCES workflow_runs,
    inputs jsonb NOT NULL,
    plan jsonb,
    result_ledger bytea,
    dispatched_at timestamptz,
    checkpoint int NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS pending_dispatch ON run_snapshots(run_id) WHERE dispatched_at IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS one_publication ON document_versions(document_id,op_batch_id)
    WHERE op_batch_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_issues ON workspaces USING gin(issue_ids);
COMMIT;
