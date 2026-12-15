BEGIN;
ALTER TABLE organizations DROP CONSTRAINT IF EXISTS organizations_provider_check;
ALTER TABLE organizations ADD CONSTRAINT organizations_provider_check
    CHECK (provider IN ('offline','disabled','private','remote'));
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS ocr_provider text NOT NULL
    DEFAULT 'offline' CHECK (ocr_provider IN ('offline','private','remote'));
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS policy_revision bigint NOT NULL DEFAULT 0;
ALTER TABLE organizations ADD COLUMN IF NOT EXISTS policy_lock boolean;
CREATE SEQUENCE IF NOT EXISTS policy_revisions;

CREATE OR REPLACE FUNCTION bump_policy() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' OR (NEW.provider,NEW.ocr_provider) IS DISTINCT FROM (OLD.provider,OLD.ocr_provider) THEN
        NEW.policy_revision := nextval('policy_revisions');
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER inference_revision BEFORE INSERT OR UPDATE ON organizations
    FOR EACH ROW EXECUTE FUNCTION bump_policy();

CREATE OR REPLACE FUNCTION protect_run_inputs() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.inputs IS DISTINCT FROM OLD.inputs THEN
        RAISE EXCEPTION 'Run inputs are immutable';
    END IF;
    RETURN NEW;
END $$;
CREATE OR REPLACE TRIGGER immutable_inputs BEFORE UPDATE ON run_snapshots
    FOR EACH ROW EXECUTE FUNCTION protect_run_inputs();
COMMIT;
