-- An expired/collected ticket takes unpublished page results with it.
ALTER TABLE upload_tickets ADD COLUMN IF NOT EXISTS ocr_revision bigint;
CREATE TABLE IF NOT EXISTS ocr_calls (
    token uuid REFERENCES upload_tickets ON DELETE CASCADE,
    request_id text NOT NULL,
    started timestamptz NOT NULL DEFAULT clock_timestamp(),
    reserved_tokens integer NOT NULL,
    reserved_micros bigint NOT NULL,
    raw bytea,
    usage_tokens integer,
    PRIMARY KEY (token, request_id)
);
