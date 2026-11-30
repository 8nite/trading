---
title: XAUUSD Signal Acknowledgment Gap (2026-06-15)
date_modified: 2026-06-15
tags:
  - xauusd
  - executor
  - live-ops
  - troubleshooting
  - investigation
status: open
related: [MT4-Executor-EA, daily-monitor-observations, weekly-log-analysis-2026-06-14, Troubleshooting-and-Known-Issues]
---

# XAUUSD Signal Acknowledgment Gap (2026-06-15)

**Status**: Open — root cause not isolated. Manual action required (MT4 terminal access).

## Observed

Of 7 XAUUSD M1 LONG signals published in the last ~30 days, **3 were not acknowledged** by the MT4 executor:

| Date (UTC) | Direction | Strength | Tier | ACK? | Ticket |
|---|---|---|---|---|---|
| 2026-06-11 19:04 | LONG | 101 | STRONG | NO | - |
| 2026-06-10 01:20 | LONG | 124 | STRONG | NO | - |
| 2026-05-27 12:25 | LONG | 164 | MAJOR | NO | - |
| 2026-06-08 12:46 | LONG | 220 | MAJOR | YES | 248022215 |
| 2026-05-22 17:33 | LONG | 317 | MAJOR | YES | 247712411 |
| 2026-05-18 04:34 | LONG | 319 | MAJOR | YES | 247590443 |
| 2026-05-18 03:12 | LONG | 170 | MAJOR | YES | 247589037 |

**Threshold pattern**: unacked strength < 170, acked >= 170. The May 27 unacked signal at 164 is the edge case just below 170.

## Investigation Performed (2026-06-15)

Inspected three places for a strength/tier filter that could explain the gap:

1. **signal-api engine** (`internal/strategy/srbreakout/engine.go:440`): `tier(strength, cfg)` is **metadata only** — written to `metadata.tier` on the signal but **not** used to filter publication. All signals with `strength >= cfg.MinZoneStrengthToSignal` (15 for XAUUSD) are published.
2. **signal-api poll endpoint** (`internal/store/file_store.go:521 PollLatest`): filters by status/expires/symbol/timeframe/strategy. **No strength/tier filter**. Any non-acked signal within the 5-min TTL window is returned to the polling EA.
3. **MT4 EA source** (`releases/mt4/executor-ea/releases/SignalExecutor.mq4`): grep for `strength|tier|MAJOR|STRONG|MEDIUM|filter|metadata` returns **zero matches**. The EA takes any signal the API returns and attempts to place it. Lot sizing uses `ResolveOrderLots` with a `g_cfgMaxRiskPct=1.0%` cap on `AccountBalance()`.

**Conclusion**: there is no strength/tier filter anywhere in the inspected code paths. The 170-strength correlation is either:
- Coincidence in a small sample (N=7)
- A timing race: signal expires before the EA's XAUUSD poll cycle catches it
- A **hardcoded constant in the deployed MT4 binary** that is not in the source repo (the .mq4 source compiles to .ex4 binary; the binary could have been edited locally or have a build-time constant that didn't make it back to source)

## XAUUSD Polling Cadence (from executor logs)

Per-symbol polls run sequentially with ~20-30s gap per symbol. With 5 live symbols, a full XAUUSD poll cycle is ~100-150s. Signal TTL is 5 min (300s), so the timing math usually works — but with broker round-trip latency and config reloads every 5 min, a tight race is plausible.

## Action Items

| Priority | Action | Owner | Notes |
|---|---|---|---|
| P2 | Check deployed MT4 EA binary (.ex4) for any hardcoded MinSignalStrength value | MT4 terminal operator | grep -c "MinSignal" on the compiled file may surface the constant |
| P3 | Increase XAUUSD polling frequency in the EA (faster Poll=5s setting or dedicated XAUUSD poll thread) | MT4 EA developer | Won't help if root cause is strength filter |
| P3 | Lower XAUUSD `i_min_signal` in the Pine (15 -> 5) to generate more candidates, see if more pass the gate | Pine strategy maintainer | Won't help if filter is EA-side |
| P3 | Accept current ~57% ACK rate if all other root causes ruled out | Operator | 7 signals over 30 days is not statistical significance |

## Verification Required

Cannot fully confirm root cause from this terminal — needs:
- Access to MT4 terminal running the deployed SignalExecutor.ex4
- Ability to read the compiled binary (or run debug version)
- Time-correlated MT4 logs from past 30 days at the exact timestamps of the unacked signals

## Related Notes

- [[MT4-Executor-EA]] — EA architecture, lot sizing, risk cap logic
- [[daily-monitor-observations]] — 2026-06-09 note showing XAUUSD had 0 published/0 acknowledged
- [[weekly-log-analysis-2026-06-14]] — flagged XAUUSD as "highest live-PnL impact" issue
- [[Troubleshooting-and-Known-Issues]] — historical MT4 5203 transport errors (unrelated to this gap)

## Resolution Log

- 2026-06-15: Initial detection via daily-trade-monitor. 3 of 7 XAUUSD signals unacked. Investigated. Pattern identified (strength < 170). Root cause not isolated.
