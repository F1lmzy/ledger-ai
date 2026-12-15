BEGIN;
-- Keep the exact PDF under the same hold/erasure lifecycle as the workspace.
CREATE TABLE IF NOT EXISTS distribution_previews (
    id uuid PRIMARY KEY,
    document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    version_id uuid NOT NULL REFERENCES document_versions ON DELETE CASCADE,
    fingerprint text NOT NULL,
    binding jsonb NOT NULL,
    digest text NOT NULL CHECK (digest = encode(sha256(pdf), 'hex')),
    pdf bytea NOT NULL,
    UNIQUE (document_id, fingerprint)
);
CREATE TABLE IF NOT EXISTS distribution_approvals (
    preview_id uuid PRIMARY KEY REFERENCES distribution_previews ON DELETE CASCADE,
    principal uuid NOT NULL REFERENCES principals,
    approved_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
COMMIT;
