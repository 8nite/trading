---
date_modified: 2026-10-01T00:45:00Z
tags: [ai-team, daily-brief, hsi, nightly, 2026-09-30, settlement, no-trade-band, explore-put, trailing-stop]
status: completed
related: [brief-hsi-nightly, hsi-decision-cadence, no-trade-band, fired-unfilled, push-hsi]
---

# HSI Nightly Heal Brief — 2026-09-30 (Wednesday)

Phase: nightly · System: hsi · Run ~20:40–20:45 EDT (2026-10-01T00:40–00:45Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-10-01T00:40Z). Daytime baseline: `brief-hsi.json` 04:40 EDT
(`behavior_status=ok`: 28/28 runs, explore PUT trailed +10.3%, new PUT held) +
`decision-hsi.json` 05:03 EDT (dual HOLD: s1 conviction gate + explore hold echo).
This note verifies the evening settlement against that baseline.
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-hsi-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-09-30-nightly.md`, but that
path is already the MT4 nightly record (written 20:24 EDT), and `2026-09-30-nightly-fm.md`
is expected for FM. Per the established collision precedent (`-fm`/`-mt4`/`-hsi`
suffixes, same as 2026-09-25/28/29) this HSI record lives at `2026-09-30-nightly-hsi.md`
and `memory_path` in the brief JSON points here — nothing was overwritten.

**Verdict: status=ok · behavior_status=ok** — the full HKT session settled cleanly:
28/28 decision runs with zero gaps, all 20 HOLDs inside the no-trade band, 8 s1 PUT-leans
correctly gated (7 conviction + 1 no-liquid-option, 0 naked fired-unfilled), the prior
explore PUT trailed out +10.3% (+21 HKD broker-confirmed), the new s5 explore PUT filled
06:00 UTC and held open into the close (−7.7%, inside trail band), sidecars match the
journal (orphans empty), push-hsi 03:35 landed, and both daytime briefs emitted. No fix
attempted; nothing pending human approval for HSI.

## Behavior self-audit (expected vs actual, registry §hsi + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| ~28 decision runs, no missing hour | 28 slots 01:00–07:45 UTC | 28 decision rows, every 15 min 01:00–07:45 UTC (09:00–15:45 HKT), 0 missing slots; journal 70 rows = 28 decision + 27 skip + 14 monitor + 1 trade | ✅ pass |
| Every decision row carries 9-signal probs + weights | 28/28 complete | 0 rows missing signals/weights (independent recount; sample row carries 11 signal keys + 10 weights) | ✅ pass |
| No-trade band: HOLD final_prob ∈ [0.45,0.55] | 0 deviations | 20 HOLDs, 0 outside band (HOLD range 0.4628–0.5047; avg 0.4863) | ✅ pass |
| Fired (trade_blocked falsy) → fills | 0 fired-but-unfilled | 8 s1 PUT-leans all trade_blocked=False BUT 7 gated CONVICTION_LOW (conf 0.046–0.055 < 0.150) + 1 NO_LIQUID_OPTION — 0 naked fired-unfilled; 1 s5 explore PUT filled (order 8402610, SUBMITTED 06:00 UTC, monitored HOLD rest of session) | ✅ pass |
| State sidecars match journal (source of truth) | consistent | `HK_HSI261009P24450000.json` updated 06:15 UTC (high_water 185, peak +1.6%), `orphans.json` empty, matches 1 open journal position; closed 24400000 sidecar absent (position gone, broker-confirmed) | ✅ pass |
| push-hsi 03:35 landed | log mtime 03:35 | `push-hsi.log` mtime Sep 30 03:35 EDT, last line 3271 trades pushed | ✅ pass |
| hsi-daily + hsi-decision briefs emitted | both present | `brief-hsi.json` Sep 30 04:40 + `decision-hsi.json` Sep 30 05:03, both behavior ok / dual HOLD | ✅ pass |
| Day's logs free of new failures | no ERROR/Traceback | `hsi-cron.log` today: 0 ERROR/Traceback (tail ends `TRADING CRON END ... signal_exit=0`); `hsi.log`: 0; `hsi-monitor.log`: 0 today (the 5 Tracebacks in file are 2026-08-27 FutuError network vintage) | ✅ pass |
| Precheck executions: APPROVED-but-unexecuted + mechanically safe → execute | — | executions JSON count 0; approvals JSON count 0 — nothing to execute, nothing carried | ✅ pass |
| Cross-system late pipeline (context) | all landed | FM eod snapshot ✅ ($96,032.34 +$401.52, 16:33 EDT); push-stocks 2026-09-30 ✅ (marketQuotes=4); social-signals thru 00:15Z ✅ (dashboard state pushed, 0 open social trades); approval-executor alive (17:00 EDT entries, all reported ok, no unreachable streak) | ✅ pass |

## What went wrong / anomalies vs baseline

1. **Nothing went wrong in HSI today.** All registry expectations met; precheck quality
   `trusted` (fired-signals-filled pass, open positions plausible), health `ok`
   (trades_30d=16, open_positions=1).
2. **Session narrative (expected, not anomalous):** 8 early PUT-leans (01:00–02:45 UTC)
   all vetoed — first on NO_LIQUID_OPTION, rest on conviction — then 20 straight HOLDs
   (NO_EDGE ×19) into the close; final 07:45 run took the closing-auction hard block
   (HOLD, next window Thu 09:35 HKT). Direction split 20 HOLD / 8 PUT / 0 CALL is a
   quiet-day shape, not degeneracy (single day, no backtest support → no band-nudge).
3. **Book state:** closed HK.HSI261009P24400000 via trailing stop 02:30 UTC (+10.3%,
   +21 HKD, broker-confirmed position-gone); opened HK.HSI261009P24450000 ×1 @182 HKD
   (s5 explore forced PUT, 06:00 UTC, delta −0.39); 7 monitor HOLDs rode it from +1.6%
   to −7.7% (bid 168/ask 171, DTE 9), inside the [−25%,+50%] band — no action. Day net
   +5 HKD (realized +21, unrealized −16). Event window (China Manufacturing PMI) applied
   size_mult 0.5 on the first 4 runs only.
4. **Precheck concentration flag (info only):** `exposure-concentration` warns
   HK.HSI261009P24450000 = 100% of HSI Options gross. Trivially true for a 1-lot book;
   not a deviation, no allowlist action exists for it.
5. **Out-of-scope noise (other systems, no HSI action):** ai-team-cron.log tail is
   cosmetic stderr (`mt4-daily.sh`/`mt4-decision.sh` unquoted patterns, zero dated
   lines) — all briefs emitted. FM sleeve-engine exit 124, fm-mirofish 502s,
   pull-social HTTP 403s are other-system scope (carried in FM briefs). Futures poll
   healthy (HK.HSI2610 last 24422.0, session pre_open at 20:30Z). No HSI allowlist item
   covers any of these → noted only.

## Fix attempts (allowlist only — 0 applied, cap 3 untouched)

| id | risk | status | before → after / verification |
|---|---|---|---|
| hsi.rebuild-state | safe | skipped (no-op) | sidecars consistent with journal; orphans empty; health open_positions=1 matches |
| hsi.repush | safe | skipped (no-op) | quality `trusted`, health hsi `ok`, push-hsi 03:35 landed (3271 trades) |
| hsi.band-nudge | risky | skipped | single-day 20 HOLD / 8 PUT / 0 CALL is not ≥5-session degeneracy; no backtest support cited |
| hsi.threshold-change | manual_only | not proposed | no evidence for >0.02 weight/band change |

## Pending approvals

None for HSI. Precheck approvals/executions are both empty; no rejected fix to respect,
no carryover owed.

## Decisions

- Nightly heal: no fix applied; session verified settled — 28/28 runs, 20 HOLDs
  in-band, 8 s1 PUT-leans gated, prior explore PUT banked +21 HKD, new explore PUT
  held open (−7.7%, in-band).
- Did not touch state files, config, or thresholds; no cosmetic fixes.
