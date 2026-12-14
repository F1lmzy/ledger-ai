-- Private immutable plan: don't expose assumptions through progress_json/SSE.
CREATE TABLE IF NOT EXISTS drafting_plans (
    run_id UUID PRIMARY KEY REFERENCES workflow_runs(id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK (mode IN ('full','audit_only','draft_only')),
    assumptions JSONB NOT NULL,
    sections JSONB NOT NULL
);
