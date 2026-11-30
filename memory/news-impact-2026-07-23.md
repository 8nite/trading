---
title: Fund Manager News Impact sub-tab
date_modified: 2026-07-23
tags: [fund-manager, news-impact, mongo, signals, decision-making, debate]
status: active
related: [INDEX]
---

# News Impact sub-tab — 2026-07-23

Added `/fund-manager/news-impact` sub-tab to the trading dashboard, showing how news sentiment drives daily trading decisions.

## Data model (algo_trading MongoDB)

- `news_scores`: per-ticker per-day aggregate with `score`, `article_count`, embedded `articles[]` with `compound` and `decay_weight`
- `signals`: per-ticker decisions with `final_score`, `scores.{news, fundamental, technical}`, `debate` (5 LLM analyst votes + confidences + reasonings + risk_flags), `market_context`
- `strategy_versions` (deployed): weights `F=0.5, N=0.2, T=0.3`; BUY ≥0.35, STRONG ≥0.7, SELL ≤-0.35
- `run_logs`: daily run summaries with macro regime + cross-asset context

Verified: `final_score = 0.5×fundamental + 0.2×news + 0.3×technical` reproduces signal docs exactly.

## Files created/modified

| File | Change |
|---|---|
| `lib/mongo.ts` | +5 read functions: `getDeployedStrategyVersion`, `getNewsImpactDays`, `getNewsScoresForDay`, `getSignalsForDay`, `getRunLogsForDay` |
| `components/FundTabs.tsx` | New client tab bar (Overview / News Impact) |
| `app/fund-manager/layout.tsx` | New shared layout with title + tabs |
| `app/fund-manager/page.tsx` | Removed duplicated `<h1>` (moved to layout); kept circuit-breaker badge |
| `app/fund-manager/news-impact/page.tsx` | New server-rendered page |

## UI sections

1. Day strip — last 14 UTC days as pills, colored by avg score
2. Day summary cards — avg score, bullish/bearish, articles, signals
3. "How the decision is made" — formula + thresholds from deployed strategy
4. Macro context — regime, cross-asset risk/dollar/curve from run_logs
5. Signals table — decision, final, news/fund/tech, news contribution, debate consensus
6. Drill-down (`?ticker=`) — LLM debate votes/confidences/reasonings + risk flags + scored articles
7. News impact ranking — all tickers ranked by |contribution|

## Verification

- `npm run typecheck` — clean
- `npm run lint` — clean
- `npm run build` — clean, `/fund-manager/news-impact` in route table
- Live render tested: 2026-07-23 (IDR/CALM signals with full debate), 2026-07-22 (news-only, degrades), empty day (graceful)
