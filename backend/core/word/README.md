# Word redlines (Agent 3)

From the repository root, use Python 3.12+:

```sh
python -m pip install -e packages/contracts -r backend/core/word/requirements.txt pytest
python -m pytest -q backend/core/word/tests
```

Use one `backend.core.word.WordRedlineEngine` per drafting snapshot.
Call `extract_anchors(original, document_id=...)` once, or construct the engine
with persisted `ClauseAnchor` objects. Pass the latest bytes to
`apply_redline(latest, proposal)` under the caller's document lock. Do not
refresh baseline anchors before checking a stale proposal. UUIDs are scoped
to the document, using unique paraId values or a text/context fallback.

The caller must verify citations and authorize assumptions before applying.
The result is (bytes, GateDecision). Persist `details["CASCADE_WARNING"]`
as an issue when present. For PROTECTED_REVISION the returned document
contains only a conflict comment, **not** the proposed edit. Queue branch
resolution from the decision details. Use `flag_open_item` to comment on
unsupported placeholders without changing text. The engine does not write
to a database or modify files.

Projections return main-story paragraphs joined by LF. Agent-only projections
display other authors' changes in accepted view without removing their XML.
Global Reject All rejects prior authors' redlines too, so compare it with
Reject All of the input, not the original accepted text. The compiler passes
an independent intended text to `verify_roundtrip(..., expected_text=...)`.
Supply that argument for standalone checks of the intended replacement;
two packages alone cannot establish what was requested.

Scope: one paragraph per operation, including paragraphs in table cells.
The engine refuses to split mixed control, drawing and field runs. It copies
other stories without editing them. The cascade scanner recognizes quoted
definitions, parenthetical aliases and literal numbered section/article
references, not Word's calculated numbering or every legal drafting convention.
