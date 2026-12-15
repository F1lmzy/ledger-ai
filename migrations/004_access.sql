BEGIN;
CREATE TABLE IF NOT EXISTS organizations (
    org text PRIMARY KEY,
    retention_days int CHECK (retention_days >= 0),
    provider text NOT NULL DEFAULT 'offline' CHECK (provider = 'offline')
);
CREATE TABLE IF NOT EXISTS principals (
    principal uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    issuer text NOT NULL, subject text NOT NULL, display_name text NOT NULL,
    UNIQUE(issuer,subject)
);
CREATE TABLE IF NOT EXISTS memberships (
    org text REFERENCES organizations, principal uuid REFERENCES principals,
    administrator boolean NOT NULL DEFAULT false,
    PRIMARY KEY(org,principal)
);
-- No default owner, not even for a local Phase 2 database.
CREATE TABLE IF NOT EXISTS ownership (
    matter_id uuid PRIMARY KEY REFERENCES workspaces ON DELETE CASCADE,
    org text NOT NULL REFERENCES organizations, held boolean NOT NULL DEFAULT false,
    UNIQUE(matter_id,org)
);
CREATE TABLE IF NOT EXISTS assignments (
    matter_id uuid, org text, principal uuid,
    role text NOT NULL CHECK(role IN ('lead','contributor','viewer')),
    grant_id uuid NOT NULL DEFAULT gen_random_uuid(),
    PRIMARY KEY(matter_id,principal),
    FOREIGN KEY(matter_id,org) REFERENCES ownership(matter_id,org) ON DELETE CASCADE,
    FOREIGN KEY(org,principal) REFERENCES memberships ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS discovery ON assignments(principal,org);
ALTER TABLE upload_tickets ADD COLUMN IF NOT EXISTS grant_id uuid;
ALTER TABLE editor_sessions ADD COLUMN IF NOT EXISTS grant_id uuid;
ALTER TABLE editor_sessions ADD COLUMN IF NOT EXISTS expires timestamptz;
ALTER TABLE run_snapshots ADD COLUMN IF NOT EXISTS grant_id uuid;
ALTER TABLE run_snapshots ADD COLUMN IF NOT EXISTS initiator uuid REFERENCES principals;
ALTER TABLE run_snapshots ADD COLUMN IF NOT EXISTS generation integer NOT NULL DEFAULT 0;
ALTER TABLE run_snapshots ADD COLUMN IF NOT EXISTS correlation uuid;
CREATE TABLE IF NOT EXISTS audit_log (
    seq bigserial PRIMARY KEY, logged_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    actor uuid REFERENCES principals, service text NOT NULL,
    org text, matter_id uuid, action text NOT NULL, resource uuid,
    outcome text NOT NULL, correlation uuid NOT NULL
);
CREATE OR REPLACE FUNCTION immutable_audit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN RAISE EXCEPTION 'audit log is append-only'; END $$;
DROP TRIGGER IF EXISTS append_only ON audit_log;
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_log
FOR EACH STATEMENT EXECUTE FUNCTION immutable_audit();
REVOKE ALL ON audit_log FROM PUBLIC;

CREATE TABLE IF NOT EXISTS blob_leases (
    digest text PRIMARY KEY, expires timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS worker_pulse (
    service text PRIMARY KEY, last_seen timestamptz NOT NULL DEFAULT now()
);
COMMIT;
