---
title: HSI Options v07x Upgrade — Futures Overnight Gap Factor, Econ Gate Demotion, Calendar Expansion & Chinese News Lexicon
date_modified: 2026-08-21
tags: [hsi, options, futures, overnight-gap, economic-calendar, news-sentiment, lexicon-zh, decision-blend, v07x, dashboard]
status: active
related: [hsi-decisions-tab-2026-07-24, hsi-trades-table-fields-fix-2026-08-12]
---

# HSI Options v07x Upgrade (2026-08-21)

## Summary
Comprehensive upgrade of the Hang Seng Index (HSI) daily option decision system from `v07w` to `v07x` and corresponding updates to the Trading Dashboard (`app/hsi-options/decisions/page.tsx`).

---

## 1. Key Changes in HSI Decision Engine (`financial-assistance/hsi`)
1. **Futures Factor (`futures: 0.16`)**: Added 15m Futu OpenD poller running 24/5 on cron. Calculates overnight gap against previous cash close ($\text{IC} = +0.060, p = 0.0028$), basis relative to cash, and 1-hour momentum.
2. **Econ Events Demoted to Gate-Only (`econ_events: 0.00`)**: Eliminated constant 0.50 probability dilution in the decision blend; economic releases now act solely as sizing multipliers or trade execution blocks.
3. **Rebalanced Decision Weights (Sum = 1.10)**:
   - `model`: 0.28
   - `ta`: 0.20
   - `futures`: 0.16 *(new)*
   - `macro`: 0.12
   - `fundamental`: 0.08
   - `volatility`: 0.08
   - `flow`: 0.08
   - `news`: 0.08
   - `intermarket`: 0.06
   - `intraday`: 0.04
4. **Expanded Economic Calendar**: Added 2025–2027 HK/CN public holidays, monthly HSI option expiry dates, and deterministic generators for HK & China macro events. Verified blackout budget is 6.33% (well within $\le 15\%$ budget).
5. **Bilingual Chinese Financial News**: Built `src/hsi/lexicon_zh.py` for Traditional/Simplified Chinese sentiment scoring and expanded RSS sources across Google News HK, RTHK, and SCMP.

---

## 2. Trading Dashboard Updates (`trading-dashboard`)
- **`app/hsi-options/decisions/page.tsx`**:
  - Updated `DEFAULT_WEIGHTS` to include `futures: 0.16`, set `intermarket: 0.06`, set `intraday: 0.04`, and removed `econ_events` from the weighted sum.
  - Added `futures` to `SIGNAL_LABELS` and `SIGNAL_ORDER` with informative description.
  - Updated formula explainer to reflect the 10-factor weighted probability equation.
  - Updated gate summary to document the economic blackout and expiry gates.
  - Verified Next.js 14 production build (`bun run build`).
