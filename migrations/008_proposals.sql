BEGIN;
CREATE TABLE IF NOT EXISTS proposal_sets (
    proposal_set_id uuid PRIMARY KEY,
    matter_id uuid NOT NULL REFERENCES matters ON DELETE CASCADE,
    document_id uuid NOT NULL REFERENCES documents ON DELETE CASCADE,
    base_version_id uuid NOT NULL REFERENCES document_versions ON DELETE CASCADE,
    issue_id uuid,
    decision_ids uuid[] NOT NULL DEFAULT '{}',
    dependency_fingerprint text NOT NULL,
    request_hash text NOT NULL,
    status text NOT NULL CHECK (status IN ('PENDING', 'READY', 'STALE', 'FAILED')),
    initiator uuid REFERENCES principals,
    grant_id uuid,
    payload_json jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS proposal_sets_dedup
    ON proposal_sets(matter_id, document_id, base_version_id, dependency_fingerprint, request_hash)
    WHERE status IN ('PENDING', 'READY');
CREATE INDEX IF NOT EXISTS proposal_sets_matter
    ON proposal_sets(matter_id, created_at DESC);
COMMIT;
