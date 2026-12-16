# Word tracked changes

The Word engine changes a DOCX package in memory. It returns the new bytes and a `GateDecision`.
The caller controls file storage, document locks, and publication.

## Apply one change

1. Create one [WordRedlineEngine](engine.py) for the starting version. Call `extract_anchors(original, document_id=...)` once.
2. Keep the anchors for that version. Each anchor identifies a paragraph and its context.
3. Verify the [citations](../ingest/README.md). Check permission for each assumption.
4. Lock the document. Pass the latest bytes and the proposal to `apply_redline(latest, proposal)`.
5. Check the decision before you save the result. Do not replace the original anchors to force a match.

| Result | Action |
| --- | --- |
| `PROTECTED_REVISION` | Review the conflict comment. The engine did not apply the proposed text. |
| `CASCADE_WARNING` in the decision details | Record an issue. Check definitions and references that the edit can affect. |
| No evidence for a blank | Use `flag_open_item` to add a comment without changing the text. |

The single-change operation works in one paragraph, including a table cell.
The engine refuses unsafe splits in fields, drawings, and mixed controls.
The reference check does not interpret all automatic numbering.

## Verify a group of changes

[The batch compiler](batch.py) combines edits and handles empty table cells.
[The signature module](signature.py) checks for matching execution text in footers.
[The verifier](oracle.py) compares the result with the intended text.

Supply an independent `expected_text` to `verify_roundtrip`.
Compare the result after **Reject All** with the input after **Reject All**.
This command also rejects changes from earlier authors. A comparison with the accepted input can give a false failure.

## Run the tests

Use Python 3.12 in a virtual environment. Run these commands from the repository root:

```sh
python -m pip install -e packages/contracts -r backend/core/word/requirements.txt pytest
python -m pytest -q backend/core/word/tests
```
