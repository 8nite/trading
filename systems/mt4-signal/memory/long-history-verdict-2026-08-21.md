---
title: Long-history validation verdict (architecture B3)
date_modified: 2026-08-21
tags: [long-history, validation, yfinance, quantstats, val-mt4, no-live-pine]
status: active
related:
  - "[[backtest-robustness-guide]]"
  - "[[engine-bargap-fix-2026-08-21]]"
---

# Long-history validation verdict (B3)

Re-validates the 5 live MT4 strategies over 10-20y of **daily** yfinance data (GC=F, CL=F, ^GSPC/ES=F, DX-Y.NYB, BTC-USD) using a simple daily-python port of the live S&R consolidation-zone breakout rules. **No live Pine files were changed** (sha256-proven below).

## Scope & method
- Years requested: 20. Offline re-run: True.
- Per-symbol config ported faithfully from `signal-api/strategy/*.pine` (see `scripts/long_history/strategies.py`).
- Daily-bar adaptations (documented, not lookahead): intraday session filter is a no-op on daily bars; one position at a time (no pyramiding/reversal); bar-gap stop-fill (B2) applied; min_sl_ticks converted via live broker tick_size.
- Decade windows: calendar decades present in each symbol's data.

## Per-strategy verdicts (full history)

| Symbol | Source Pine | Trades | PF | WR% | Net | MaxDD | Verdict |
|---|---|---|---|---|---|---|---|
| XAUUSD | `XAUUSD_v2026-05-22-recalibrated.pine` | 62 | 1.365 | 43.548 | 831.918 | -892.082 | **edge holds** |
| WTI | `WTI_v2026-08-14-overlap-session.pine` | 61 | 1.141 | 29.508 | 26.446 | -62.991 | **degrades** |
| SPX500 | `SPX500_v2026-07-29-minsl-fix.pine` | 181 | 1.032 | 40.331 | 258.585 | -1329.878 | **degrades** |
| USDINDEX | `USDINDEX_v2026-06-27-h1.pine` | 80 | 1.038 | 43.750 | 2.160 | -10.408 | **degrades** |
| BTCUSD | `BTCUSD_v2026-05-28-h1.pine` | 117 | 0.773 | 38.462 | -40976.067 | -96737.573 | **fails** |

## Per-decade breakdown

| Symbol | Window | Trades | PF | WR% | Net | MaxDD | Verdict |
|---|---|---|---|---|---|---|---|
| XAUUSD | 2000s | 9 | 1.356 | 44.444 | 73.813 | -175.198 | edge holds |
| XAUUSD | 2010s | 28 | 1.115 | 42.857 | 92.427 | -273.616 | degrades |
| XAUUSD | 2020s | 20 | 1.036 | 40.000 | 44.574 | -892.082 | degrades |
| WTI | 2000s | 6 | 0.649 | 16.667 | -14.965 | -33.013 | fails |
| WTI | 2010s | 33 | 1.098 | 27.273 | 7.479 | -36.666 | degrades |
| WTI | 2020s | 11 | 1.720 | 36.364 | 25.446 | -13.506 | edge holds |
| SPX500 | 2000s | 26 | 1.134 | 46.154 | 95.111 | -239.376 | degrades |
| SPX500 | 2010s | 103 | 0.807 | 38.835 | -550.628 | -992.410 | fails |
| SPX500 | 2020s | 50 | 1.024 | 40.000 | 103.761 | -1329.878 | degrades |
| USDINDEX | 2000s | 12 | 1.165 | 50.000 | 1.899 | -7.880 | degrades |
| USDINDEX | 2010s | 44 | 1.048 | 43.182 | 1.362 | -6.921 | degrades |
| USDINDEX | 2020s | 19 | 1.348 | 47.368 | 3.896 | -4.884 | edge holds |
| BTCUSD | 2010s | 56 | 0.543 | 39.286 | -8132.566 | -10749.197 | fails |
| BTCUSD | 2020s | 59 | 0.796 | 35.593 | -32800.933 | -96737.573 | fails |

## Recommendations (promotion/demotion only — no auto live changes)

- **XAUUSD: edge holds** in long-history daily re-validation (PF 1.365). Live config defensible; continue live monitoring. No change recommended.
- **WTI: degrades** in long-history (PF 1.141 ≥1.0 but <1.3). Edge is thin over the long run; tighten risk per-trade or restrict to favorable regimes. Research before any live change.
- **SPX500: degrades** in long-history (PF 1.032 ≥1.0 but <1.3). Edge is thin over the long run; tighten risk per-trade or restrict to favorable regimes. Research before any live change.
- **USDINDEX: degrades** in long-history (PF 1.038 ≥1.0 but <1.3). Edge is thin over the long run; tighten risk per-trade or restrict to favorable regimes. Research before any live change.
- **BTCUSD: fails** long-history (PF 0.773). Edge does not survive the long daily window. Do NOT promote any relaxation; consider demotion/research if live results corroborate.

## Prefix-truncation invariance (no lookahead, VAL-MT4-013)

| Symbol | Cut date | Full≤cut | Truncated | Invariant |
|---|---|---|---|---|
| XAUUSD | 2014-08-18 | 27 | 27 | YES |
| XAUUSD | 2020-08-19 | 42 | 42 | YES |
| BTCUSD | 2019-06-25 | 50 | 50 | YES |
| BTCUSD | 2023-01-22 | 84 | 84 | YES |

All truncation checks **PASS (no lookahead)**.

## Live Pine files untouched (sha256 before == after, VAL-MT4-014)

```
0fc76667c9476c23ab863f2d72f30b36890996fa757224f7537298a220e56597  /home/herbert/signal-algo-trade/signal-api/strategy/BTCUSD_v2026-05-28-h1.pine
72bbd41bf88274d8409c4a8074d138e09319ccbebdb6d09d2c00dd3c3f159845  /home/herbert/signal-algo-trade/signal-api/strategy/SPX500_v2026-07-29-minsl-fix.pine
2739417d6d61db99be4cb6728502b719c28bd47b9a737b05fb076746e7b4b78b  /home/herbert/signal-algo-trade/signal-api/strategy/USDINDEX_v2026-06-27-h1.pine
ed4b9a00911dba509330f51357a326a01a53d466c08deaefd2216771f22d8b90  /home/herbert/signal-algo-trade/signal-api/strategy/WTI_v2026-08-14-overlap-session.pine
db03f21ee399ec447e90134aa794febe49f99c7e8f5c2652cef4adad602cc23c  /home/herbert/signal-algo-trade/signal-api/strategy/XAUUSD_v2026-05-22-recalibrated.pine
```

The harness only **reads** these files to port the rules; it never writes them.

## Artifacts
- Tearsheets: `scripts/long_history/output/tearsheet_<SYM>.html`
- Summary: `scripts/long_history/output/summary.csv` / `summary.md`
- Per-strategy trades: `scripts/long_history/output/trades_<SYM>.csv`
- Cached daily data: `scripts/long_history/cache/<SYM>.csv`

