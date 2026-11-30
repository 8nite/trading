---
title: "SPX500 deploy gate OVERRIDDEN by user — 6/8 config redeployed WITH i_min_sl fix (2026-07-29, ACTIVE)"
date_modified: 2026-07-29
tags: [spx500, gate-override, user-decision, i_min-sl, tick-unit-fix, minsl-fix, active, rollback-condition, expected-losing]
related: [LATEST-SUMMARY, spx500-rejected-config-removed-2026-07-20, spx500-phase1-recalibration-2026-07-24, spx500-gate-override-2026-07-27, spx500-tp-too-close-false-alarm-2026-07-27, spx500-collector-400-fix-2026-07-29]
status: active-override
---

# SPX500 deploy gate OVERRIDDEN by user (2026-07-29) — ACTIVE, with i_min_sl fix

## Status: ACTIVE (override in effect)

User chose to redeploy SPX500 for live data despite the deploy gate. **Unlike
the 2026-07-27 override (which starved from minute 1), this deploy includes the
`i_min_sl` tick-unit fix**, so the strategy will actually generate signals.
Backtest expectation: PF ~0.50 (losing), net −403 pts / 12 wks. User accepts;
wants live data over the backtest verdict.

## What changed vs the 7/27 override

The 7/27 override (`spx500-gate-override-2026-07-27`) redeployed the rejected
6/8 pine **unchanged** → `i_min_sl=12` → 0.12-pt SL floor (no-op) → every
breakout hit `tp_too_close` → 0 signals in ~4h → rolled back same day.

This deploy applies the fix isolated by `spx500-tp-too-close-false-alarm-2026-07-27`:
**`i_min_sl: 12 → 1200`**. At broker `point_size=0.01` this gives a 12-pt SL
floor (was 0.12 pts), which is what lets `tp_too_close` stop rejecting
candidates. Backtest with this exact value: 0 → 73 trades over May–Jul 2026.

## What was deployed

- **Base config:** `releases/pine/_rejected/2026-06-08-m1-relaxed-attempt/SPX500_v2026-06-08-m1-session-fix.pine`
- **New file (with fix):** `signal-api/strategy/SPX500_v2026-07-29-minsl-fix.pine`
  - Single change: `i_min_sl = input.int(12 → 1200, ...)` (line 118)
  - Header comment documents the tick-unit rationale + the override caveat.
- **ConfigMap:** `signal-api-strategy` (ns `algotrade`) rebuilt from the
  strategy dir → now 6 keys incl. the new SPX500 file.
- **Env vars:** `INSTRUMENTS` and `COLLECTOR_INSTRUMENTS` re-extended with
  `SPX500` (these had been cleaned up earlier 2026-07-29 in
  `spx500-collector-400-fix-2026-07-29`; that cleanup is now reverted as part
  of this override).
- **Image:** unchanged (`weekly-fixes-20260720`). No code/image change — pine + env only.
- **Pod:** `kubectl set env` triggered the rollout (ConfigMap volume mount
  picked up automatically). Rolled 1/1 Ready.

## Key live params (for audit)

- Timeframe: M1 | Lookback: 100 | Buckets: 150 | active_pct: 40 | max_zone_w: 7
- min_signal: 20 (Medium tier) | min_break_pct: 0.08% | min_tp_pct: 0.20%
- **min_sl: 1200 ticks = 12 pts @ point_size 0.01** (the fix)
- min_rr: 1.5 | session: "" (empty — trades all hours) | both directions
- retest: OFF | confirm: ON | trend_bias: OFF

## Verification (2026-07-29 ~02:54Z)

- `srbreakout scan summary symbol:SPX500 bars_total:2156 ... live_strategy:true`
  — strategy loaded, engine ran it. ✓
- Bar ingest for SPX500 returns 201 (was 400 "no strategy configured"). ✓
- 0 bar-ingest 400s in the window. ✓
- `i_min_sl=1200` confirmed in the live ConfigMap. ✓
- Collector re-added SPX500 after its ~5m instrument refresh; executor polling. ✓

NOTE: `signals_generated:0` on the first observed bar is normal — not every
bar qualifies (needs a Medium+ zone breakout in-session meeting R:R + TP
distance). The strategy is NOT starved at the engine level (it processed 2156
bars, detected 7 breakouts in the last cycle). First real signal is the
passive verification.

## Rollback conditions (agreed — auto-monitor via dashboard detectors)

Roll back to offline state (remove file from strategy dir + ConfigMap, drop
SPX500 from both env vars, `kubectl rollout restart`) if ANY:

1. **Live P&L gate (primary):** 20 executed SPX500 positions post-redeploy →
   compute net + WR + realized PF. Roll back if **net < −$30 OR PF < 0.5**.
   (Backtest expects exactly this — PF ~0.50 — so this gate is likely to fire.
   That is the override either earning live confirmation or self-correcting,
   same contract as the 7/27 override.) **Auto-monitored** in
   `trading-dashboard/lib/actions.ts` (detector `mt4-spx500-override`: fires
   critical when net < −$30 or PF < 0.5 at N≥20; info "holding" when clear;
   info "warm-up" at 10–19; plus `mt4-spx500-catastrophic-loss` for any single
   trade < −$40). Surfaces on overview + Telegram via the alerts CronJob.
2. **Starvation gate:** 14 days with 0 executed signals → roll back (config is
   dead at this price despite the fix). Less likely this time (i_min_sl fixed)
   but kept as a safety net.
3. **Single-trade catastrophic loss:** any single SPX500 trade losing **> $40**
   → review immediately (June-sample worst-case scale).

Rollback is the reverse of deploy and is exactly the cleanup documented in
`spx500-collector-400-fix-2026-07-29` (remove pine, rebuild CM, drop env vars).

## Honest expectation (agent view, for the record)

Per `spx500-tp-too-close-false-alarm-2026-07-27`: with i_min_sl fixed, the
strategy fires (73 trades/12wks backtest) but realizes inverted R:R
(avgWin 11.9 vs avgLoss 18.1 pts), net −403 pts, PF ~0.50. Gross of commission
still −104 pts → the problem isn't friction; the M1 zone-breakout concept
doesn't have edge at $7,465 in this regime. June was worst (58 trades, −281 pts).

Probability of durable profitability is low per existing evidence. User wants
live data over the backtest; override recorded with a measurable gate.

## What was NOT done (still open)

- No new backtest / no Phase-1 visual recalibration at $7,465 (the only path
  memory lists as potentially viable). This override does not refute Phase-1's
  bottom-line; it just adds the missing i_min_sl fix so the live test is fair.
- No trailing-TP / ATR-exit redesign (the durable fix if SPX500 is to have real
  edge). Open item from Phase-1.

## Lesson reinforced

The 7/27 override starved because the i_min_sl bug was unfixed. This override
is the same user decision + the one bug fix that makes the test meaningful.
Pattern: when overriding an evidence-backed gate, fix the known parameter bugs
first so the override actually tests the hypothesis (edge at this price) rather
than silently confirming "config is broken." A starved override teaches
nothing; a firing-but-losing override either earns its place or trips the P&L
gate — either way it self-corrects.
