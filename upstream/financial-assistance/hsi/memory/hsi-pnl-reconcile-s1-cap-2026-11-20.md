---
title: HSI P&L reconcile + per-contract reporting + s1 qty cap
date_modified: 2026-11-20
tags: [hsi, pnl, reconciliation, sizing, risk, dashboard, sleeve-attribution]
status: active
related: [hsi-profitability-levers-2026-11-14, hsi-eod-flatten-2026-10-19, sleeve-registry, hsi-explore-fill-2026-09-04]
---

# P&L reconcile + per-contract reporting + s1 qty cap (2026-11-20)

Full-journal replay (106 trade files, 5,353 rows, 06-05→11-19) surfaced three
facts that change the profitability picture from [[hsi-profitability-levers-2026-11-14]].

## 1. Lifetime P&L reconciled: full-journal −3,917; live 91d window +428

Journal CLOSED rows, full history (44 unique, deduped code+order_id):
**−1,427, WR 43.2%**. Plus 3 fills that expired worthless with no close row
ever journaled:

- `HK.HSI260629C25200000` ×5 @222 → −1,110 (June, pre-sleeve s1)
- `HK.HSI260629C24800000` ×5 @238 → −1,190 (June, pre-sleeve s1)
- `HK.HSI261009C24600000` ×1 @190 → −190 (Oct, s5_explore)

Full-journal all-in: **−3,917, of which expired −2,490**. Verified by executing
the real `matchHsiOutcomes` + `getHSIStrategyPnL` against the journal
(file fallback): s1_control 12 trades / 57 contracts / −4,140 / −72.6 per
contract; s5_explore 35 / 35 / +223 / +6.4; total −3,917.

Caveat: the live dashboard reads Mongo, which `push-hsi.py` fills on a
rolling ~90d window — June/July/Aug rows have aged out there, so live shows
the windowed subset: **TOTAL +428** (s1 +205 on 2 trades, s5 +223 on 35,
expired −190 Oct s5 CALL only). Both numbers are correct for their windows;
do not compare them naively. The 11-14 doc's −724 (full-journal tool,
window through 11-06) matches neither the journal CLOSED sum at 11-05
(−1,534) nor any windowed cut — ~810 of its s1 figure is unexplained.
Until reconciled, journal CLOSED-sum + auto-expire is the source of truth;
the doc's figures should not size positions.

Dashboard already footnotes the expired component (now generic text, was
hardcoded "June CALLs").

## 2. Sleeve P&L, size-normalized (live dashboard values)

| sleeve | trades | contracts | realized | /contract |
|---|---|---|---|---|
| s1_control | 12 (10 closed + 2 expired) | 57 | −4,140 | **−72.6** |
| s5_explore | 35 (34 closed + 1 expired) | 35 | +223 | **+6.4** |

Raw sleeve totals (+413 s5 vs −1,840 s1 closed-only) flatter s5 because it
trades qty-1 vs s1's qty-5. Per-contract keeps the same verdict (s5 sole
profitable sleeve) at honest scale. `HSIStrategyPnL.contracts/perContract`
added in `lib/hsi.ts`, rendered on `/hsi-options`, covered in
`tests/hsi.test.ts` (16 pass, `tsc` clean).

## 3. s1 loss-containment cap: max 1 contract (temporary)

s1 qty-5 stops printed the five worst lifetime losses
(−1,055/−660/−380/−285/−245); one repeat wipes ~10 s5 winners. The two Nov
s1 fills were still qty-5. Cap: `sleeves.s1_control.max_qty: 1` in
`config/settings.yaml`, honored in `scripts/run_signal.py` via the existing
`max_contracts` plumbing (s1 path only; explore already forces qty-1;
s2/s4 uncapped). Verified by config-parse check (effective s1 max = 1).
**Revert at n=50 s1 closes** (currently 10 closed + 2 expired): delete the
`max_qty` key. Conviction gate (0.15) and all other levers untouched.

## Open (not done)

- ~810 gap between the 11-14 doc's s1 −1,030 and the journal's s1 −1,840
  for the same window — needs the doc's analysis script/inputs, not redone here.

## Also fixed (same session)

- Stale-history guard false-trip: `MAX_STALE_DAYS` 3 → 5 in
  `scripts/run_signal.py`. Calendar-day counting aborted the healthy 10-20
  session (Fri 10-16 bar + Mon 10-19 Chung Yeung holiday = 4d stale). A real
  multi-day feed break still trips within a week; >1d still warns every run.

## 2026-11-20 follow-up (journal, broker-confirmed 02:15 UTC)

- 11-19 s5 PUT (`HK.HSI261127P22600000` ×1 @197) triggered `CLOSE_TAKE`
  11-20 02:00 UTC at +77.2% (bid 349, order 8605910, DTE 7, held ~20h);
  broker-confirmed close 02:15 UTC, **realized +152 HKD**.
  s5 realized +223 → ≈+375. Third straight PUT-hold-by-design win
  (11-18 +119, 11-20 +152); PUT sleeve holds overnight by design,
  EOD-flatten stays CALL-path only.
