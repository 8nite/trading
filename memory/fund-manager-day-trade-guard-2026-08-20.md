---
title: Fund Manager Day-Trade Guard (T+1), Debate Veto & Entry Gates
date_modified: 2026-08-20
tags: [fund-manager, algo-trading, day-trading, risk-management, t+1, debate-veto, concentration, k8s, dashboard]
status: active
related: [build-2026-07-20, k8s-deploy-2026-07-22, news-impact-2026-07-23]
---

# Fund Manager Day-Trade Guard (T+1), Debate Veto & Entry Gates

## Incident Summary

Across 4 trading sessions in August 2026, the Fund Manager system executed 3 unintended same-day buy & sell round trips:
1. **SLNG (2026-08-17):** Buy 200 @ $47.38 (13:30 UTC), Sell 200 @ $45.49 (14:15 UTC) → **-$378.00** (-3.99%)
2. **GOOG (2026-08-18):** Buy 40 @ $193.30 (13:30 UTC), Sell 40 @ $193.12 (14:30 UTC) → **-$7.32** (-0.10%)
3. **FSS (2026-08-20):** Buy 170 @ $47.00 (17:05 UTC), Sell 170 @ $46.86 (17:21 UTC) → **-$24.05** (-0.30%)

Total bleed: **-$409.37**.

## Root Cause Analysis

The root cause was a friction loop between the rule-based engine and the `/adaptive-trading` opencode LLM review agent:
1. **Multi-Agent Debate Veto was advisory-only:** The engine placed orders for tickers despite unanimous or near-unanimous debate pushback (SLNG had consensus SELL 4/5; FSS had consensus HOLD 4/5).
2. **Engine Lacked Cancelled-Order Memory:** When the opencode agent or risk manager cancelled bad unfilled orders, the engine placed them again in the very next session (FSS was cancelled 3 times across 3 days, GOOG 2 times).
3. **Issuer Family Concentration was Unmanaged:** `risk.py` checked symbol-level limits but had no awareness of multi-class share structures (buying GOOG when GOOGL already accounted for 7.96% of the book pushed Alphabet exposure to 15.9%).
4. **No T+1 / Holding Period Guard:** The strategy config had `min_hold_days = 30`, but it was dead code never referenced in execution paths. Programmatic sell paths (`place_sell_order`, `trail_profit_stops`, `auto_exit_stop_violations`) and ad-hoc market orders from the LLM agent could exit positions minutes after entry.

## Implemented Fixes

### 1. `algo-trading` Host Execution Layer
- **Hard Debate Veto (`signals/engine.py`):**
  If debate consensus is `SELL`, `STRONG_SELL`, or `HOLD`, or if `avg_confidence < 0.65`, the signal status is hard-blocked as `blocked_debate` (`vetoed_by_debate: True`).
- **14-Day Cancelled-Order Memory Guard (`signals/engine.py`):**
  Engine queries `orders` collection for orders cancelled or expired in the last 14 days and skips placing new buy orders for those tickers (`status: "blocked_cancel_cooldown"`).
- **Issuer Family Exposure & Saturation Limits (`execution/risk.py`):**
  Added `FAMILY_MAP` (e.g. `GOOG` + `GOOGL` -> `ALPHABET`) and `check_family_exposure` (capped at 8.0% max family exposure). Added `check_book_saturation` (blocks entries if ≥4 positions are at/near the 8% cap).
- **Hard T+1 Day-Trade Guard (`execution/day_trade_guard.py`):**
  `assert_not_day_trade(ticker)` compares the position's ET entry session against the current ET session. Enforces a strict minimum hold across all programmatic exits (`place_sell_order`, `trail_profit_stops`, `auto_exit_stop_violations`).
- **Sanctioned Close Utility (`execution/close_position.py`):**
  CLI tool for manual / operational position exits that respects the T+1 guard, handles open bracket cancellations, and records reflection reasons.
- **Agent Skill & Decision Rules Binding (`SKILL.md` & `decision-rules.md`):**
  Added rule §0 in `.claude/skills/adaptive-trading/SKILL.md` and `fm.no-day-trade` / `fm.debate-veto` / `fm.family-cap` in `scripts/ai-team/decision-rules.md` banning ad-hoc Alpaca market orders and same-day exits.

### 2. `trading-dashboard` Oversight & Detection Layer
- **Same-Day Detection Query (`lib/mongo.ts`):** `getSameDayRoundTrips(days=14)` aggregates orders by ET session date and identifies matched intraday buy/sell executions.
- **Cache Layer (`lib/cache.ts`):** Added `cachedSameDayRoundTrips`.
- **Action-Item Detector & Telegram Alerts (`lib/actions.ts`):**
  `fm-day-trade` detector surfaces critical action items if any same-day round trip is detected within 7 days, routing directly into the 5-minute alerts evaluator (`lib/alerts.ts`) and Telegram notifications.
- **Fund Manager UI Panel (`app/fund-manager/page.tsx`):**
  Dedicated "Same-Day Round Trips (14d)" panel displaying date, ticker, buy/sell times, execution prices, shares, duration, realized P&L, and run IDs.

## Validation & Verification

1. **Python Unit Tests:**
   155 unit tests passed in `~/financial-assistance/algo-trading/` (including 9 specific guard tests in `tests/test_day_trade_and_decision_guards.py` verifying SLNG, GOOG, and FSS fixtures).
2. **Next.js & Docker Build:**
   Clean TypeScript compilation and standalone bundle packaging in `registry.nexvision.cc/8nite/trading-dashboard:day-trade-guard-20260820`.
3. **Kubernetes Rollout:**
   Deployed to namespace `trading` via `k8s/deployment.yaml`. Health check `/api/health` confirmed operational.

- **`fm-day-trade` detector cutoff (2026-08-21, image `fm-guard-cutoff-20260821b`):** the detector originally alerted on ALL round trips in a 7d lookback, so the 3 pre-guard incidents kept re-firing critical + Telegram until they aged out (~08-24/25/27). `lib/actions.ts` now filters to ET date > `DAY_TRADE_GUARD_LIVE = "2026-08-20"` — pre-guard trips are documented history, not active breaches. FM page panel still shows full 14d. A post-guard trip alerts critical with "guard is being bypassed" detail. Raise the constant if the guard is ever re-deployed after new incidents.

## Post-deploy verification (2026-08-21)

- Mongo (`algo_trading.orders`, 14d fills grouped by ET session): zero new round trips after FSS (last pre-fix incident 08-20 17:05–17:22 UTC).
- First post-fix run `20260821-170020` completed: 22 candidates, **0 signals generated** (debate veto / gates doing their job), 0 orders.
- **`fm-day-trade` alert resolved 2026-08-21**: detector now filters pre-guard trips (see cutoff note above) — alert gone from /api/actions immediately after deploy; no waiting for the 7d window to age out.
