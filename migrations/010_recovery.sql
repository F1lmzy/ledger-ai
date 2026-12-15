BEGIN;
-- One transactional serialization point. The nonce distinguishes divergent histories.
CREATE TABLE IF NOT EXISTS recovery_head (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    lineage uuid NOT NULL DEFAULT gen_random_uuid(),
    revision bigint NOT NULL DEFAULT 0,
    stamp uuid NOT NULL DEFAULT gen_random_uuid()
);
ALTER TABLE recovery_head ADD COLUMN IF NOT EXISTS restored_from jsonb;
INSERT INTO recovery_head DEFAULT VALUES ON CONFLICT DO NOTHING;
REVOKE ALL ON recovery_head FROM PUBLIC;

CREATE OR REPLACE FUNCTION advance_controls() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    UPDATE public.recovery_head SET revision=revision+1, stamp=gen_random_uuid();
    IF NOT FOUND THEN RAISE EXCEPTION 'missing control head'; END IF;
    RETURN NULL;
END $$;
REVOKE EXECUTE ON FUNCTION advance_controls() FROM PUBLIC;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['principals','memberships','assignments','ownership','organizations']
    LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS control_change ON %I', t);
        EXECUTE format('CREATE TRIGGER control_change AFTER INSERT OR DELETE OR UPDATE OR TRUNCATE
            ON %I FOR EACH STATEMENT EXECUTE FUNCTION advance_controls()', t);
    END LOOP;
END $$;
DROP TRIGGER IF EXISTS control_erasure ON audit_log;
CREATE TRIGGER control_erasure AFTER INSERT ON audit_log FOR EACH ROW
    WHEN (NEW.action='erased') EXECUTE FUNCTION advance_controls();
-- Old approvals cannot be current if later review state was lost.
ALTER TABLE workspaces ADD COLUMN IF NOT EXISTS recovery_epoch uuid;
DROP TRIGGER IF EXISTS control_approval ON distribution_approvals;
CREATE TRIGGER control_approval AFTER INSERT OR UPDATE OR DELETE OR TRUNCATE
    ON distribution_approvals FOR EACH STATEMENT EXECUTE FUNCTION advance_controls();

CREATE OR REPLACE FUNCTION approved_workspace_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    IF EXISTS (SELECT FROM public.documents d JOIN public.distribution_previews p
               ON p.document_id=d.id JOIN public.distribution_approvals a ON a.preview_id=p.id
               WHERE d.matter_id=NEW.matter_id) THEN
        UPDATE public.recovery_head SET revision=revision+1, stamp=gen_random_uuid();
    END IF;
    RETURN NULL;
END $$;
REVOKE EXECUTE ON FUNCTION approved_workspace_changed() FROM PUBLIC;
DROP TRIGGER IF EXISTS control_review ON workspaces;
CREATE TRIGGER control_review AFTER UPDATE OF revision ON workspaces
    FOR EACH ROW EXECUTE FUNCTION approved_workspace_changed();
COMMIT;
