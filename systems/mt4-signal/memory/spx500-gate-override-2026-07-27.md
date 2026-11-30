---
title: "SPX500 deploy gate OVERRIDDEN by user — 6/8 rejected config redeployed at $7,465 (ROLLED BACK SAME DAY)"
date_modified: 2026-07-27
tags: [spx500, gate-override, user-decision, no-agent-recommendation, rollback-condition, rejected-config, rolled-back, tp-too-close-false-alarm]
related: [LATEST-SUMMARY, spx500-rejected-config-removed-2026-07-20, spx500-phase1-recalibration-2026-07-24, spx500-tp-too-close-false-alarm-2026-07-27, h1-strategy-starvation-2026-06-02]
status: rolled-back-2026-07-27
---

# SPX500 deploy gate OVERRIDDEN by user (2026-07-27) — ROLLED BACK SAME DAY

## Final status

**ROLLED BACK 2026-07-27 ~23:30Z, same day as the override.** After the
override was deployed, the user asked "is `tp_too_close` a bug or false
alarm?" Backtest via tradingchart ([[spx500-tp-too-close-false-alarm-2026-07-27]])
proved:

1. `tp_too_close` itself is NOT a bug.
2. The real bug was `i_min_sl=12` tick-unit mismatch (same as WTI 7/20).
3. Fixing the SL-floor bug makes signals fire (0 → 73 trades / 12 wks)
   but the strategy is still net **−403 pts / PF ~0.50** at $7,465.

Neither the as-redeployed config (would starve via the unfixed SL bug)
nor the SL-fixed variant (PF 0.50, losing) is deployable. User chose
rollback. Override is reverted; SPX500 is offline again. The original
deploy gate from [[spx500-rejected-config-removed-2026-07-20]] and
[[spx500-phase1-recalibration-2026-07-24]] is reinstated.

The rest of this file documents the override while it was active
(kept for the audit trail per §13 of the memory contract — overrides
and their reversals are durable decisions, not deletable history).

## What was deployed

- **File:** `releases/pine/_rejected/2026-06-08-m1-relaxed-attempt/SPX500_v2026-06-08-m1-session-fix.pine`
  → copied to `signal-api/strategy/SPX500_v2026-06-08-m1-session-fix.pine`
- **Cluster ConfigMap:** `signal-api-strategy` (namespace `algotrade`)
  gained the same data key.
- **Pod:** `signal-api` rollout-restarted to pick up the new ConfigMap
  volume mount.
- **Image:** unchanged (`weekly-fixes-20260720`).
- **Env vars:** `INSTRUMENTS` and `COLLECTOR_INSTRUMENTS` already
  included `SPX500` (never removed) — no deploy change needed there.

## What config is now live (key params)

- Timeframe: M1
- `i_lookback=100` (NOTE: comment header says 200 but the input default
  is 100 — the live value is 100)
- `i_buckets=150`, `i_active_pct=40.0`, `i_max_zone_w=7`
- `i_min_signal=20` (Medium tier threshold for trades)
- `i_min_break_pct=0.12%` (= $8.96 at $7,465)
- `i_min_tp_pct=0.60%` (= $44.79 at $7,465)
- Session: 0935–1600 ET (US equity session)
- Both directions (longs re-enabled 2026-05-26)

## Why the gate blocked (recap — see prior files for full evidence)

1. **`tp_too_close` scale mismatch (root cause).** At $7,465 the M1
   zone geometry produces ~4-pt SL risk. `i_min_rr=1.5` → TP candidate
   ≈6 pts. `MinTP=0.60%` floor = 44.8 pts → every candidate rejected.
2. **MinBreak disease.** Same scaling: 8.96-pt filter rejects ~3,559
   real 0–2-pt breakouts.
3. **Phase-1 sweep exhausted all axes** (MinTP, MinBreak, retest,
   session, directions, lookback 100/150/200/300/500/1500). Best PF
   at N≥5 was **0.25** on the 5/11 file. The 6/8 file (now redeployed)
   was not directly swept in Phase-1 because the 5/11 file was the
   validated baseline, but the failure mode is structural
   (price-scale mismatch), not file-specific.
4. **June live result on this same 6/8 config was small-sample.**
   +$78 / 19 trades / then halted (5 breakouts → 0 signals) — that halt
   is the same starvation mode Phase-1 later characterised.

## Honest expectation (agent view, for the record)

At $7,473 (current close) the redeployed config will most likely:
- Fire few or zero signals initially (same `tp_too_close` mode).
- If signals do fire (relaxed breakout conditions on a volatile day),
  realized R:R is likely inverted per Phase-1 — winners cut, losers run.

Probability of durable profitability is low per the existing evidence.
The user accepts this risk and wants live data over the Phase-1
backtest result.

## Rollback condition (agreed)

Roll back to offline state (remove file from ConfigMap + active strategy
dir, restart pod) if **any** of these triggers:

- **Live P&L gate:** 20 executed SPX500 positions post-redeploy →
  compute net + WR + realized PF. Roll back if net < −$30 OR PF < 0.5.
  (Same gate class as the WTI bleed detector in
  `trading-dashboard/lib/actions.ts:127-147`.)
- **Starvation gate:** 14 days post-redeploy with 0 executed signals →
  roll back (config is dead at this price; not worth keeping the
  collector spam).
- **Single-trade catastrophic loss:** any single SPX500 trade losing
  > $40 (the June sample's worst-case scale) → review immediately.

Rollback action is the reverse of deploy: remove the file from the
ConfigMap, remove from `signal-api/strategy/`, `kubectl rollout
restart`, retire the dashboard-side SPX500 code again.

## What was NOT done

- No new backtest was run before this deploy. The 7/24 Phase-1 evidence
  stands; this is an override, not a refutation.
- No code change to the Pine file. The same file that was removed on
  7/20 is what's redeployed on 7/27.
- No trailing-TP / ATR-exit redesign (the only path the 7/24 note lists
  as potentially viable). That work remains open and is the durable
  fix if SPX500 is to have a real edge at this price.

## Dashboard side (trading-dashboard repo)

- `app/mt4-signals/page.tsx:11` — SPX500 added back to specs list.
- `lib/dataquality.ts:100` — SPX500 filter removed (treated as
  first-class strategy again).
- `lib/actions.ts` — `mt4-spx500-collector-spam` detector and the
  SPX500-only stale severity downgrade retired.

## Lesson (do not rediscover)

A user override against an evidence-backed deploy gate is the user's
call to make. The agent's job is to (a) surface the gate and evidence
clearly before acting, (b) record the override with rationale and
rollback condition so the next session does not silently inherit a
state that contradicts other memory, and (c) define a measurable
rollback so the override either earns its place or self-corrects.

**This time the override self-corrected in one extra hop.** The user's
follow-up question ("is tp_too_close a bug?") surfaced that Phase-1's
diagnosis was misattributed. The misattribution didn't change the
bottom-line verdict (concept still has no edge at $7,465), but it did
uncover a real `i_min_sl` tick-unit bug. Net result of the override:
one extra backtest cycle, one new bug documented, one rollback. No live
P&L impact (strategy produced 0 signals during its ~4 hours live
because the SL bug starved it from minute 1, as predicted).

## Rollback actions taken (2026-07-27 ~23:30Z)

- Removed `signal-api/strategy/SPX500_v2026-06-08-m1-session-fix.pine`
  from local repo.
- Recreated `signal-api-strategy` ConfigMap from the local dir (now 4
  files: BTCUSD, USDINDEX, WTI, XAUUSD). No SPX500 entry.
- `kubectl rollout restart deployment/signal-api` — verified
  `strategies.symbols` is back to 4-tuple, SPX500 stale again, collector
  400s resumed.
- Reverted trading-dashboard changes: `app/mt4-signals/page.tsx:11`
  (specs list back to 4), `lib/dataquality.ts:100` (SPX500 filter
  restored), `lib/actions.ts` (collector-spam detector and SPX500-only
  severity downgrade restored).
- Typecheck + lint both green.

State is now identical to pre-override (2026-07-27 ~18:00Z), with two
new memory entries as the only durable artifacts:
[[spx500-gate-override-2026-07-27]] (this file) and
[[spx500-tp-too-close-false-alarm-2026-07-27]].
