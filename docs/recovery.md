# Recovery inventory (through 009)

| Owner | Data and disposition |
|---|---|
| Database owner | Dump all application tables, including immutable versions and dependencies, workspaces (ledger, scan readings, reviews), spans, indexes, plans, snapshots, workflow events, proposals, inference journals, exact distribution PDFs and approvals. Derived indexes and projections stay pinned, never re-infer decisions. |
| Storage owner | Copy all versions (including branches, exports), originals, raw scanned documents, raw DocLang, crops and inventory artifacts. Page image hashes identify rendered evidence, not separate objects. Preserve live upload digests; staging keys and active write leases are temporary GC exclusions, not committed documents. |
| Security | Preserve identity, assignments, ownership, policy and append-only audit including erasure tombstones. Maintain current controls independently of the document dump. |
| Operations | Invalidate editor sessions and upload tickets (including ticket-scoped OCR calls); committed OCR evidence lives with versions. Discard pulses, replace orchestration and reconcile from checkpoints. |
| Editor/provider administrators | Terminate sessions, expire vendor caches, logs and replicas under separate approved schedules. Confirm deletion; primary GC cannot recall downloads. |
| Backup custodian | Approve encrypted-set expiry and offsite replica destruction subject to holds. Isolate obsolete sets until destruction. |
