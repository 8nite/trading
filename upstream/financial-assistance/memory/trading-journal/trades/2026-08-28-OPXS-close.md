---
title: "OPXS Close — Aug 28, 2026 (-8.25% harvest on discipline breach)"
tags:
  - trade
  - close
  - harvest
  - risk-discipline
  - veto-gap
symbol: OPXS
date: 2026-08-28
pnl: -513.36
pnl_pct: -8.25
status: closed
setup: "Breach of -8% risk discipline — harvested via sanctioned close_position, T+16 eligible"
---

# OPXS Close — 558 shares @ $10.10 (Aug 28, 2026)

> [!danger] **Harvest on discipline breach — not a panic sell.**
> Held since 2026-08-12 (16 trading days, T+16 eligible). Static bracket stop at $7.13 (-36%) was never a real risk control — breach of the book's -8% discipline forced this close.

## Execution
- **Entry:** 558 sh @ $11.15 (2026-08-12) — flagged at entry: unanimous HOLD debate (5/5, conf 0.25), going-concern + material-weakness flags, critical_data_missing
- **Exit:** 558 sh @ $10.10 via `execution.close_position OPXS` — cancelled open TP bracket (20.56) then market sell order 67968a04
- **Realized:** **-$513.36 (-8.25%)**, proceeds ~$5,636 → cash 46.4% ($46,116)
- **T+1 compliance:** eligible (T+16), sanctioned path (cancel bracket → market sell → Mongo trade_log + reflection)

## Why now
1. **Discipline breach:** -8.25% exceeds the -8% book rule; holding longer violates risk framework. System-review #6 (2026-08-25) flagged OPXS at -7.35% as "tighten to -8% or harvest on bounce" — it bounced to -7.44% (08-27) then broke lower.
2. **No thesis to defend:** OPXS had no durable thesis file — entry was a news-driven artifact (news 0.818, tech -0.007) that the debate correctly rejected but the engine executed anyway (advisory-only veto for plain BUYs).
3. **Warsh hawkish day is the right tape to harvest weak industrials:** hawkish clarity hits weak balance sheets hardest; freeing 5.7% equity for genuine green-sector pullback entries is optionality.

## Lesson
- **Tech-floor pre-filter (≥ −0.1) would have blocked this at stage 1** — same fix that would have saved 5 CRUS debates (tech -0.285). OPXS tech -0.007 was the 2026-08-12 version of the same leak.
- **Entry veto gap:** plain-BUY debate veto was advisory-only; thesis-overlay-only hard blocks let degenerate candidates through. The veto now enforced as default (08-24/25) closes this class.
- **Loss accounting:** OPXS realized loss joins SLNG (-$378), FSS (-$24), GOOG (-$7) as the 4th engine-disagreement cost — total ~$922 in avoidable fills now priced into the infrastructure fix priority.

## Linkage
- Entry: [[trades/2026-08-12-OPXS-long]] · Daily: [[daily/2026-08-28]] · Weekly: [[weekly-reviews/2026-W35]] · System review: [[system-reviews/2026-08-25]]
