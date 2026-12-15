# Independent Financing Worksheet — Solstice Robotics, Inc. (Series A)

This worksheet defines one fully specified, non-Helioform financing deal calculated independently by hand, plus one non-supported instrument case that must halt automatic allocation.

## Supported policies

- **Supported instrument family:** `post_money_valuation_cap_safe` (post-money valuation cap SAFE converting into a shadow preferred series on a pre-money basis using Company Capitalization = outstanding Common + existing option plan reserve + converting SAFEs, excluding the financing pool increase, where cap price `<=` cash round price).
- **Supported rounding policies:** `floor_whole`, `half_up_whole`, `half_even_whole`, `exact_unrounded` (explicitly chosen; never inferred from display formatting).

## Deal A — Solstice Robotics, Inc. (Fully Specified, Reconciled)

- **Currency:** USD | **Capitalization Date:** 2026-09-30 | **Security Class:** Series A Preferred Stock
- **Rounding Policy:** `floor_whole` (exact whole shares; zero residual on primary deal)
- **Approvals & Share Definitions:** Restated Certificate, Board Consent, Cap Table (`Summary!A1:F8`), Signed SAFE & Holder Consent all verified.

### Source-by-source inputs

| Input Key | Source | Locator | Exact Value | Notes |
|---|---|---|---|---|
| `common_outstanding` | Cap Table (`Cap_Table.xlsx`) | `Summary!B6` (`=SUM(B2:B3)`) | `7,500,000` shares | Founders: Aria Patel (`4,500,000`), Devon Brooks (`3,000,000`) |
| `options_outstanding` | Cap Table + Board Consent | `Summary!C6` (`=SUM(C4:C5)`) | `600,000` shares | Grants: Priya Nair (`350,000`), Owen Park (`250,000`) — exact match |
| `plan_reserve` | 2025 Equity Incentive Plan | `p.1` | `1,500,000` shares | Existing unallocated = `1,500,000 - 600,000 = 900,000` |
| `post_money` | Series A Term Sheet | `p.1` | `$32,500,000` | Post-closing fully diluted valuation |
| `pool_percent` | Series A Term Sheet | `p.1` | `10%` | Target post-closing unallocated option pool |
| `cash:Northstar Ventures LP` | Commitment Letter (Lead) | `p.1` | `$4,875,000` | Committed cash (15.0% of post-money) |
| `cash:Redwood Seed Fund II, L.P.` | Commitment Letter (Co-Inv) | `p.1` | `$1,625,000` | Committed cash (5.0% of post-money) |
| `max_additional_cash` | Series A Term Sheet | `p.1` | `$1,500,000` | Uncommitted additional closing ceiling (excluded from closing totals) |
| `safe:Boreal Angels LLC` | Post-Money SAFE (Signed) | `p.1` | `$1,000,000` | Converted principal; `Series A-1 Preferred Stock` |
| `cap:Boreal Angels LLC` | Post-Money SAFE (Signed) | `p.1` | `$10,000,000` | Post-money valuation cap; no discount, no MFN |

### Independent calculation & expected values

1. **SAFE dilution:** `1,000,000 / 10,000,000 = 0.10`
2. **SAFE Company Capitalization:** `(7,500,000 + 1,500,000) / (1 - 0.10) = 10,000,000` shares
3. **SAFE Conversion Price:** `$10,000,000 / 10,000,000 = $1.000000` (`<= $2.500000` round price)
4. **SAFE Shares (`Series A-1`):** `$1,000,000 / $1.00 = 1,000,000` shares
5. **Committed Cash Total:** `$4,875,000 + $1,625,000 = $6,500,000` (`$1,500,000` ceiling excluded)
6. **Residual Ownership Fraction:** `1 - 0.10 - (6,500,000 / 32,500,000) = 1 - 0.10 - 0.20 = 0.70`
7. **Post-Closing FD Shares:** `(7,500,000 + 600,000 + 1,000,000) / 0.70 = 13,000,000` shares
8. **Series A Cash Price:** `$32,500,000 / 13,000,000 = $2.500000` per share
9. **Cash Shares:** Northstar = `1,950,000` (`15.0%`); Redwood = `650,000` (`5.0%`); Total = `2,600,000`
10. **Option Pool:** Target available = `1,300,000` (`10.0%`); Increase = `400,000`; New reserve = `1,900,000`
11. **Identity Check:** `7,500,000 + 600,000 + 1,300,000 + 1,000,000 + 1,950,000 + 650,000 = 13,000,000`; `13,000,000 * $2.50 = $32,500,000`.

## Deal B — Unsupported Instrument Stop Case

Adding a convertible promissory note held by **Cinder Credit Partners LLC** (`$500,000` principal, `20%` conversion discount, `6%` simple annual interest, MFN clause, uncapped) introduces `instrument_family = "convertible_note"` outside `post_money_valuation_cap_safe`. Automatic allocation **must stop** with `UNSUPPORTED_INSTRUMENT` while keeping verified capitalization inputs intact.
