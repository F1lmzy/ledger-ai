BEGIN;
-- One transactional serialization point. The nonce distinguishes divergent histories.
CREATE TABLE IF NOT EXISTS recovery_head (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    lineage uuid NOT NULL DEFAULT gen_random_uuid(),
    revision bigint NOT NULL DEFAULT 0,
    stamp uuid NOT NULL DEFAULT gen_random_uuid()
);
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
COMMIT;
