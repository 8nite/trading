---
title: "Engine Refill Loop — Order Memory Gap"
tags:
  - lesson
  - infrastructure
  - engine-refire
  - order-memory
  - debate-veto
  - risk-management
lesson_type: infrastructure
date: 2026-08-20
---

# Engine Refill Loop — Order Memory Gap

## The Lesson
The algo engine **has no memory of cancelled/agent-closed orders**. A BUY it generates, gets cancelled (or gets closed externally), and is **re-submitted on the next run** — the exact ticker, same size. Observed: FSS fired 08-17 (cancelled), 08-18 (cancelled), 08-20 (**filled, agent-closed −$24**). This is the same family as the earlier CVSA loop and the GOOG re-fill (08-18, −$7.32).

## Why It Matters
- In a cap-saturated book, every re-submission is a **concentration incident waiting to happen** (was 1 bad fill away from 15.9% Alphabet concentration on 08-18).
- Every execution of a **debate-mismatched** signal (consensus HOLD/SELL, avg_conf < 0.65) is a small structural leak — SLNG was −$378 on a SELL 4/5 debate; FSS −$24 today on HOLD 4/5.

## Rule
> **Never re-fire a BUY for a ticker whose order was cancelled or closed (externally or by the agent) within the last 7–14 days, unless the thesis is re-verified by a fresh debate with avg_conf ≥ 0.65 and no HOLD/SELL dissent.**

## Action Items
1. **Order-memory pre-filter** (tuning item #2, now escalated): do not re-fire cancelled/agent-closed tickers within N days — 🚨 **2nd consecutive agent-close, must-fix**.
2. **Debate veto for BUY execution** (tuning item #1): block/require-override when consensus = SELL/HOLD with STRONG_DISAGREEMENT or avg_conf < 0.65. FM prop `fm.appr-debate-gating` expired 08-19 — re-extend.
3. Same mechanism prevents GOOG (Alphabet) concentration duplication: track position-family exposure (GOOGL+GOOG), not just ticker-level.

## Backlinks
- [[trades/2026-08-20-FSS-close]] · [[trades/2026-08-18-GOOG-close]] · [[system-reviews/2026-08-18]] · [[lessons/2026-08-17-four-buy-day-debate-veto-gap]]
