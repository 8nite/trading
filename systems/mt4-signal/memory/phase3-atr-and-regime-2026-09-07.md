---
title: Phase 3 status — ATR measurement, regime split, H1-trend blocked on harness
date_modified: 2026-09-07
tags: [phase3, atr, baseline, backtest-harness, wti]
status: active
related: [baseline-replay-2026-09-06.md]
---

# Phase 3 status (2026-09-07)

## 1. ATR-normalized setup measurement — DONE (thin sample)

Method: H1 ATR(14) at signal hour (retained H1 bars) vs signal stop distance.
Overlap only 17 signals (100-signal history page x H1 depth):

| Symbol | n | Median stop/ATR | <0.5x |
|---|---|---|---|
| WTI | 13 | 1.25x | 1 |
| SPX500 | 2 | 0.32x | 2 |
| XAUUSD | 1 | 0.15x | 1 |
| BTCUSD | 0 | — | — |

## 2. Regime split — the important finding

WTI stop widths on fills (valid open_price only):

| Closes | n | Median stop% | Floor |
|---|---|---|---|
| May | 135 | 0.256% | 0.074% |
| Jun | 42 | 0.285% | 0.100% |
| Aug | 28 | 0.756% | 0.645% |
| Sep | 5 | 0.676% | 0.646% |

The tiny-stop pathology (May-Jul) was fixed by the 07-20 retune
(i_min_sl 600 = hard $0.60 floor, visible exactly). Recent WTI stops sit at
~1.25x H1-ATR — structurally sane. The full-history baseline mixes two
regimes; the honest Phase 3 gate is current-regime only.

## 3. Current-regime baseline gate (Aug-Sep closes, corrected sizing)

42 fills (WTI 37, SPX 3, XAU 2): actual +$3.31 → corrected **-$920.75**,
PF **0.61**, WR **21.4%**, 0 budget rejects. Sane stops did not rescue the
edge — selectivity (not sizing) is the problem. Any Phase 3 experiment must
beat PF 0.61 on current-regime fills (full-history bar: PF 0.74).

## 4. H1-trend filter experiment — BUILT, VALIDATED, STAGE 1 INCONCLUSIVE

Experiment file: `/tmp/wti-h1trend/WTI_h1trend_stage1.pine` (live WTI +
`i_use_h1_trend` gate; H1 emulated from M1 hour-rollovers because
request.security is stubbed AND bare `minute`/`hour()` calls return na —
time builtins REQUIRE the explicit `time` arg: `hour(time)` works).
Disposable in /tmp — recreate from this description if lost.

Validation (window 2026-04-01→04-14, in-pine 0.04% commission):
file-parity with filter off reproduces baseline exactly (N=1, +14.92);
polarity mutant (shorts_require_h1_up) diverges from correct build —
gate discriminates live in both directions, not vacuous.

| Filter | N | WR (L/S) | PF | Net | MaxDD |
|---|---|---|---|---|---|
| Baseline | 1 | -/100% | inf | +14.92 | 0.00 |
| +H1 trend | 2 | -/50% | 2.46 | +8.85 | 6.07 |

INCONCLUSIVE: N=1-2 cannot resolve anything (ladder smoke needs N≥5).
Blocker is now DATA, not harness: Mongo `ohlc_data` is stale (newest XAU
2026-06-17, everything else 2026-04-17) and empty-range requests trigger an
unbounded fallback that hot-loops the single-threaded server (this was the
"wedged harness" — plus Node's 300s server kill + localhost/::1 vs IPv4
listener quirk; use TRADINGCHART_URL=http://127.0.0.1:3000).
Next: refresh the import pipeline, then Stage 1 on a current-regime window.

Cached datasets (workspace-persisted, /tmp gets wiped):
`memory/replay-cache-positions-2026-09.json` (472 fills),
`memory/replay-cache-late-signals-2026-09.json` (42 current-regime signals).
