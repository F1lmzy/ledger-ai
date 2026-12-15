"""Read-only release capability markers, not a migration history."""
MARKERS = {
    "004": {"assignments.grant_id", "run_snapshots.generation", "version_indexes.summary"},
    "005": {"organizations.policy_lock", "organizations.policy_revision", "organizations.ocr_provider"},
    "006": {"inference_calls.result"},
    "007": {"ocr_calls.raw", "upload_tickets.ocr_revision"},
    "008": {"proposal_sets.proposal_set_id"},
    "009": {"distribution_previews.id", "distribution_approvals.preview_id"},
    "010": {"recovery_head.restored_from", "workspaces.recovery_epoch"},
    "011": {
        "upload_tickets.ingest_state", "upload_tickets.ingest_after",
        "upload_tickets.ingest_attempt", "upload_tickets.ingest_created",
        "upload_tickets.ingest_notified",
    },
}
COLUMNS = """
SELECT c.relname || '.' || a.attname AS capability
FROM pg_catalog.pg_class c JOIN pg_catalog.pg_attribute a ON c.oid=a.attrelid
WHERE c.relnamespace='public'::regnamespace AND a.attnum>0 AND NOT a.attisdropped
"""


def capabilities(columns):
    return {key: required <= columns for key, required in MARKERS.items()}
