-- psql -v runtime=ledger_app -f infra/runtime.sql (as the non-runtime migration owner).
-- The indicated login must not own these objects or inherit the owner role.
BEGIN;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO :"runtime";
GRANT SELECT ON principals,memberships,organizations TO :"runtime";
GRANT SELECT,INSERT ON ownership,matters,document_versions,version_indexes,blobs,run_events TO :"runtime";
GRANT SELECT,INSERT,UPDATE ON documents,workspaces,upload_tickets,
    editor_sessions,run_snapshots,workflow_runs,blob_leases,worker_pulse,proposal_sets TO :"runtime";
GRANT SELECT,INSERT,DELETE ON assignments TO :"runtime";
-- SELECT FOR SHARE on immutable policy rows needs UPDATE on at least one column.
GRANT UPDATE (policy_lock) ON organizations TO :"runtime";
GRANT UPDATE (grant_id) ON assignments TO :"runtime";
GRANT UPDATE (org) ON ownership,memberships TO :"runtime";
GRANT SELECT,INSERT ON inference_calls TO :"runtime";
GRANT UPDATE (result) ON inference_calls TO :"runtime";
GRANT SELECT,INSERT ON ocr_calls TO :"runtime";
GRANT UPDATE (raw,usage_tokens) ON ocr_calls TO :"runtime";
GRANT SELECT,INSERT ON distribution_previews,distribution_approvals TO :"runtime";
GRANT INSERT ON audit_log TO :"runtime";
GRANT USAGE ON SEQUENCE audit_log_seq_seq,run_events_id_seq TO :"runtime";
COMMIT;
