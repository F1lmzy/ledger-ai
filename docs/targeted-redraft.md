# Targeted Redrafting, Dependencies & Proposals (5A Contract for 5B–5D)

This document freezes the decision, reverse-dependency, proposal-set and protected-change interfaces introduced in 5A for downstream work in 5B, 5C and 5D.

## 1. Decision & Authority Separation

`backend/core/decisions.py` (`Decision`, `schema_version=1`) keeps three concerns distinct:

- **Issue closure (`state`)**: `RESOLVED`, `DEFERRED`, `DISMISSED`.
- **Fact authority (`authority`)**:
  - `"none"` — defer, dismiss, or plain ticket closure. **Never authorizes a fact value or unblocks competing evidence.**
  - `"evidence"` — pins one or more eligible `ChosenEvidence` spans (`span_id`, original `version_id`, `quote`, `value`) that agree on `selected_value`.
  - `"assumption"` — explicit counsel authorization (`authorize_assumption=true`, non-empty `selected_value`, empty `evidence_span_ids`).
- **Text approval**: saving a decision never mutates canonical document bytes; text changes require an explicit preview/proposal and separate apply/branch action.

`POST /api/issues/{iid}/resolve` accepts `evidence_span_ids`, `expected_state`, `expected_decision_id` and `dependency_fingerprint`. Identical retries are idempotent (HTTP 200, same `decision_id`, no duplicate review entry). Concurrent or stale decisions return HTTP `409`. Legacy `workspaces.reviews` entries without `"decision"` are adapted deterministically with `legacy=true`, `evidence=[]`, `dependency_fingerprint=""`.

`backend/core/effective.py` (`derive_effective_facts`) overlays decisions onto raw `MatterLedgerResponse` facts without mutating conflicting observations. Alternatives remain visible; withdrawing a pinned source span yields `effective_status="invalid_decision"`, `blocked_reason="source_withdrawn"` even if another source holds the same value.

## 2. Dependency Fingerprint Contract

Two layered SHA-256 hex digests govern freshness:

1. **Evidence fingerprint (`evidence_fingerprint(db, mid)`)**: hashes `{versions: {doc_id: head_version_id}, readings: [{reading, action, correction, at}]}` across all non-export documents and 4D OCR reading reviews. Returned by `GET /api/issues/{iid}/options` and checked by `POST /api/issues/{iid}/resolve`.
2. **Impact & proposal dependency fingerprint (`ProposalSet.dependency_fingerprint`)**: hashes:
   - `evidence`: `evidence_fingerprint(db, mid)`
   - `impact`: `ImpactReport.dependency_fingerprint` (document head versions, active decision IDs, affected fact keys, `(anchor_id, text_sha256)` of affected clauses, and `(span_id, formula)` of affected Excel formulas)
   - `decisions`: sorted pinned `decision_ids`

Any source upload/withdrawal, target document version advance, OCR reading review, or superseding decision changes `dependency_fingerprint`.

## 3. Proposal Identity & Persistence Contract

`backend/core/proposals.py` (`ProposalSet`, `schema_version=1`) and `migrations/008_proposals.sql` (`proposal_sets` table):

- **Proposal set identity**: deterministic `UUIDv5`:
  `uuid5(base_version_id, f"proposal:v1:{matter_id}:{document_id}:{dependency_fingerprint}:{request_hash}")`
  where `request_hash = sha256(json({document_id, issue_id, fact_keys}, sort_keys=True))`.
- **Proposal item identity**: deterministic `UUIDv5`:
  `uuid5(base_version_id, f"item:v1:{anchor_id}:{fact_key}:{old_value}:{proposed_value}:{status}")` (or `ambiguous:v1:{anchor_id}:{fact_key}`).
- **Deduplication**: `proposal_sets_dedup` unique partial index on `(matter_id, document_id, base_version_id, dependency_fingerprint, request_hash) WHERE status IN ('PENDING','READY')`. Duplicate `POST /api/matters/{mid}/proposals` returns the same `proposal_set_id` and leaves canonical bytes untouched.
- **Visibility & grant safety**: durable creation stages `PENDING` under the pinned `grant_id`, then `finalize_proposal` verifies `access.delegated` + `workspaces.revision` + live staleness before transitioning to `READY`. Only `READY`/`STALE` sets are returned by `GET /api/matters/{mid}/proposals` and `GET /api/proposals/{pid}`. A revoked grant transitions `PENDING -> FAILED` (403); an interrupted worker resumes `PENDING -> READY` via `resume_pending_proposal` without duplicating rows.

## 4. Stale Response Contract (5B–5D Consumers)

- `GET /api/proposals/{pid}` evaluates live staleness against the current workspace and returns `stale: true`, `status: "STALE"`, and `stale_reasons` (`TARGET_VERSION_CHANGED`, `SOURCE_CHANGED:<doc_id>`, `SOURCE_WITHDRAWN:<doc_id>`, `SOURCE_ADDED:<doc_id>`, `DECISION_CHANGED`, `DEPENDENCY_FINGERPRINT_MISMATCH`, `WORKSPACE_CHANGED`).
- `GET /api/proposals/{pid}?require_fresh=1` (and any downstream apply endpoint in 5B–5D) returns HTTP `409 Conflict` with:

```json
{
  "detail": {
    "error_code": "PROPOSAL_STALE",
    "message": "Proposal set is stale because source evidence, target version or decisions changed.",
    "proposal_set_id": "<uuid>",
    "pinned_dependency_fingerprint": "<sha256>",
    "current_dependency_fingerprint": "<sha256>",
    "stale_reasons": ["SOURCE_ADDED:<doc_id>"]
  }
}
```

## 5. Protected-Change & Provenance Contract

- **Protected prior revisions**: when an affected clause has `has_prior_revisions=true` (e.g. Helioform's 90/120-day counsel revision), `ProposalItem.status` MUST be `"branch_review"` with `blocked_reasons=["PROTECTED_REVISION"]`, non-empty `branch_guidance`, full selected-evidence `citations` (quote + original `version_id`), and untouched canonical bytes. Downstream appliers (5B/5C) must route `"branch_review"` items to a review branch or explicit reconciliation — never auto-replace canonical XML.
- **Ambiguous relocation**: if provenance relocation or slot matching yields 0 or >1 candidates, `ProposalItem.status` is `"conflict"` with `blocked_reasons=["AMBIGUOUS_RELOCATION"]`.
- **Provenance matching**: `prior_operations` matches prior agent edits and open-item annotations via `DocumentVersion.metadata_json` (`edits`, `open_items`, `anchor_updates`, `op_batch_id`), never author strings alone. Previously commented slots are revisited only when dependencies warrant it; repeating a cycle adds zero duplicate comments.
