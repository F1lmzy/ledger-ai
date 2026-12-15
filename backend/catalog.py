"""Read-only release capability markers, not a migration history."""
MARKERS = {
    "004": {"assignments.grant_id", "run_snapshots.generation", "version_indexes.summary"},
    "005": {"organizations.policy_lock", "organizations.policy_revision", "organizations.ocr_provider"},
    "006": {"inference_calls.result"},
    "007": {"ocr_calls.raw", "upload_tickets.ocr_revision"},
    "008": {"proposal_sets.proposal_set_id"},
    "009": {"distribution_previews.id", "distribution_approvals.preview_id"},
    "010": {"recovery_head.restored_from", "workspaces.recovery_epoch"},
}
COLUMNS = """
SELECT table_name || '.' || column_name AS capability
FROM information_schema.columns WHERE table_schema='public'
"""


def capabilities(columns):
    return {key: required <= columns for key, required in MARKERS.items()}
