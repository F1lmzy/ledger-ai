-- Null state is the legacy synchronous protocol. Expiry also pins the blob for GC.
ALTER TABLE upload_tickets
    ADD COLUMN IF NOT EXISTS ingest_state text
        CHECK (ingest_state IN ('queued','running','ready','failed')),
    ADD COLUMN IF NOT EXISTS ingest_attempt integer NOT NULL DEFAULT 0,
    ADD COLUMN IF NOT EXISTS ingest_created timestamptz,
    ADD COLUMN IF NOT EXISTS ingest_after timestamptz,
    ADD COLUMN IF NOT EXISTS ingest_notified timestamptz;

CREATE INDEX IF NOT EXISTS ingestion_due ON upload_tickets(ingest_after)
    WHERE ingest_state IN ('queued','running');
CREATE INDEX IF NOT EXISTS ingestion_progress ON upload_tickets(matter_id,grant_id,expires)
    WHERE ingest_state IS NOT NULL;
