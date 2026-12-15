CREATE TABLE IF NOT EXISTS inference_calls (
    run_id uuid REFERENCES run_snapshots ON DELETE CASCADE,
    request_id text NOT NULL,
    attempt int NOT NULL CHECK (attempt > 0),
    reserved_tokens int NOT NULL CHECK (reserved_tokens > 0),
    reserved_micros bigint NOT NULL CHECK (reserved_micros >= 0),
    started timestamptz NOT NULL DEFAULT clock_timestamp(),
    result jsonb,
    PRIMARY KEY (run_id,request_id,attempt)
);
