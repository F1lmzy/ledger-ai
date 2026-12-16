BEGIN;
CREATE TABLE IF NOT EXISTS organization_llm_config (
    org text PRIMARY KEY REFERENCES organizations(org) ON DELETE CASCADE,
    provider text NOT NULL DEFAULT 'deepseek',
    model text NOT NULL DEFAULT 'deepseek-chat',
    api_key text NOT NULL DEFAULT '',
    api_base text NOT NULL DEFAULT '',
    updated_at timestamptz NOT NULL DEFAULT now()
);
COMMIT;
