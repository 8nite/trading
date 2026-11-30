---
title: "Engine Re-Submits Cancelled Orders — Concentration Incident"
tags:
  - lesson
  - system-gap
  - concentration
  - risk-management
  - cvsa-loop-pattern
date: 2026-08-18
lesson_type: system-gap
---

# Engine Re-Submits Cancelled Orders

## The Pattern (2nd confirmed day)

08-17: Agent cancelled FSS + GOOG orders (concentration — book would hit 5 names at ~8% each on a $99k book).

08-18: Engine re-fired **the identical FSS and GOOG BUY signals** in the next run. GOOG **filled 23 sh @ $341.21** before intervention; agent closed @ $340.88 (-$7.32). GOOGL+GOOG would have been **15.9% Alphabet concentration**.

## Why it happens

- The engine's candidate generation has **no memory of cancelled/rejected orders**. Each run re-screens the same universe and can regenerate any ticker with a fresh score.
- Same root cause as the **CVSA false-BUY loop** (7+ reviews): blocked ideas are not persisted to a pre-filter.
- The 08-14 TSFA buy-count guard limits *count of buys per day*, not *which tickers* — so it doesn't catch same-ticker re-fills.

## What should have happened

- Pre-filter in ETL: exclude tickers with **cancelled orders in the last N days** (and thesis-health ≤ threshold, and crowd-fade blocked).
- This extends system-review tuning item #1 (CVSA pre-filter) to **recently-cancelled order tickers**.

## Rule going forward

> **Any engine BUY on a ticker whose order was cancelled within the prior 2 sessions is a concentration suspect — agent must verify cap headroom before letting it stand.**

## Related

- [[trades/2026-08-18-GOOG-close]]
- [[daily/2026-08-18]]
- [[daily/2026-08-17]]
- [[lessons/2026-08-06-thesis-overlay-alignment-exit]]
- [[system-reviews/2026-08-14]]
