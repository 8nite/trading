---
candidate_id: [[xau-cycle11-expansion5]]
parent: [[xau-2026-04-09-d]]
instrument: [[XAUUSD]]
phase: expansion5
gate: 2026-regime (2026-01-01 to 2026-05-26)
pf: 0.78
net_profit: -222.00
trades_n: 68
date: 2026-05-27
regime: trend
tags:
  - backtest
  - regime/trend
  - instrument/XAUUSD
  - cycle11
  - regime-mismatch
---

# Cycle 11 — XAUUSD Expansion5 Result

## Summary
The promoted config (CB=3, MB=0.12%, ActivePct=40%, longs-only, no session) passes all 2025 gates but fails the 2026 regime gate. **Regime mismatch: strategy is structurally shock-event-only.** The 2026 trending market ($4,800+ gold, persistent uptrend) produces too many false breakouts (WR=39.7%, PF=0.78, Net=-222).

## Expansion5 Baseline (2026-01-01 to 2026-05-26)
- **Config**: CB=3, MB=0.12%, AP=40%, Longs-only, no session
- **N**: 68, PF: 0.78, WR: 39.71%, Net: -222.00, DD: 356.41

## Repair Attempt #1: ActivePct=60%
- **Change**: Tighten zone quality threshold 40%→60%
- **Result**: Worse — PF=0.43, N=48, Net=-463.65
- **Reason**: Higher threshold filters more zones but remaining ones have worse entries in trend market

## Repair Attempt #2: MB=0.10%
- **Change**: Lower MinBreak 0.12%→0.10% for more signals
- **Result**: Worse — PF=0.68, N=89, Net=-433.06
- **Reason**: Lower threshold adds losing trades, WR drops to 35.96%

## Prior Loop5 Results (confirmed)
- CB=5: N=58 PF=0.73 (tighter entry, still below 1.0)
- MB=0.15%: N=45 PF=0.83 (best non-default, still below 1.0)
- No param set satisfies both 2025 shock PF>=1.0 and 2026 trend PF>=1.0

## Verdict
**Regime mismatch — no viable fix found.** The S&R breakout edge is concentrated in shock events (tariff announcements, macro shocks). The 2026 trending market (gold $4,800+) generates many signals but most are false breakouts against the trend. This is a structural limitation of a consolidation-breakout strategy in a strong trend, not a parameter problem.

## Next Action
- XAUUSD marked as completed (passes all 2025 gates, fails expansion5)
- Advance to BTCUSD in optimization sequence
- Keep production config unchanged (CB=3, MB=0.12%, AP=40%, longs-only, session=)
- Live 0-signal behavior in May 2026 is correct — the regime genuinely has no edges for this strategy
