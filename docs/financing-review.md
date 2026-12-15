# Exhibit A review (5B)

## Reproduce locally

Use Python 3.12 with backend dependencies, python-docx, pytest and the 4A
ReportLab dependency. From the worktree root, choose a **new** directory:

```sh
python -m evals.financing --out /tmp/solstice-review
python -m pytest -q backend/tests/test_financing*py backend/core/word
```

Start with `Review.md`. Compare `Original.docx` to `Selected.docx` with
markup visible. The two JSON files contain alternative pending groups,
including input locators, step values, residuals and impact. There is no
`Revised.docx`: the second selection needs review. The rehearsal uses
synthetic indexed spans and counsel selections, not OCR, live approvals
or a database. The DOCX package, tracked changes and projections are real.
The synthetic source URLs illustrate identities; no server hosts those spans.

## Reconciliation

The [independent worksheet](financing-worksheet.md) uses a $32.5M post-money
valuation, a 10% available pool and $6.5M committed cash. The $1.5M ceiling
does not buy shares. A $1M SAFE at a $10M cap gives a $1 conversion price.

| Purchaser | Cash shares at $2.50 | Shadow shares at $1 |
|---|---:|---:|
| Northstar | 1,950,000 | — |
| Redwood | 650,000 | — |
| Boreal | — | 1,000,000 |

The 3.6M new shares, 7.5M common, 600k options and 1.3M available pool sum to
13M fully diluted. Pool increase: 400k. All residuals: zero. Changing only
Boreal's selection to $1.1M gives approximately $2.46950848 per cash share.
The cash commitments stay usable. The floor policy leaves differences at
all three holders and a fractional reserve. Do not reuse the old group.

For the incomplete sample, retain the $12M lead separately from the $4M
ceiling. The known principal subtotal is $400k excluding Foxglove ($250k
versus $300k). Reconcile Sam Ruiz (15k versus 25k) and Mei Chen (25k versus
15k) individually. Confirm the capitalization date, actual commitments,
applicable conversion basis, charter, consents, shadow class and rounding.
Leave prices, purchaser shares, the pool increase and closing totals open.

## Interfaces and limits

- `GET /api/matters/{mid}/financing-preview` and the closing-issues Markdown
  use active 5A decisions. Inventory does not infer legal terms from a cap.
  Legacy sensitivity is illustrative and withheld after pricing decisions.
  Correct holder records before relying on an aggregate or a row selection.
- Only reviewed, cap-only post-money valuation-cap SAFEs with no discount,
  MFN or interest qualify. Use pre-financing pool capitalization, exclude the
  new pool increase, and require cap price no greater than the cash price.
  Unsupported instruments, pool reductions and zero denominators block.
- Select `floor_whole`, `half_up_whole`, `half_even_whole` or
  `exact_unrounded`. Decimal intermediates use 50 significant digits.
  No price rounding, implicit refunds, consideration adjustments or netting
  across purchasers. Even a remaining precision difference requires review.
- In `backend/core/financing/review.py`, call
  `review_schedule(data, target, ledger, documents, reviewed, decisions=..., changed=...)`
  with the current target bytes/index, active documents, trusted reviewed
  legal terms, latest decisions and changed fact keys. Rebind **all** numeric
  inputs from the current ledger. Do not accept client assertions as approvals.
  Cells refer to the settlement's input traces and calculation steps by key.
- **5C:** Treat `Review.pending` as one indivisible candidate. Compare its
  group ID, base version and dependency fingerprint on a fresh rebuild with
  the same seed keys. A missing redline is not an actionable edit. The API
  does not persist or publish this group. Keep the original bytes immutable.
  Use `insertion.propose_row` separately for one plain missing row; review
  and re-index the accepted structure before filling. Complex tables,
  existing allocations and multiple missing rows require manual work.
  USD schedules only. Review addresses, formatting and native Word layout.
