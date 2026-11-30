---
date_modified: 2026-10-13T00:45:00Z
tags: [ai-team, hsi, nightly, 2026-10-12]
status: final
related: ["[[2026-10-09-nightly-hsi]]", "[[2026-10-12-main]]", "[[2026-10-12-eod]]"]
---

# HSI Nightly Heal — 2026-10-12 (detail record)

Trading date Mon 2026-10-12 (ET) = full HKT session 09:30–16:00 (01:01–07:45 UTC).
Run ~20:42–20:45 EDT (00:42–00:45Z 10-13), after all late pipelines settled.
Binding: `scripts/ai-team/registry.md` (§hsi, §global). Phase `nightly`:
verify the day settled cleanly, scan logs for new failures, fix ONLY via the
allowlist. Precheck executions + approvals queues EMPTY and readable (count 0)
→ nothing APPROVED-but-unexecuted to run, nothing to re-propose.
Daytime state carried by `brief-hsi.json` (hsi-daily, 08:36Z) + `decision-hsi.json`
(09:12Z) + HSI subsystem `memory/ai-team/2026-10-12-main.md`, all re-verified
live tonight against the journal (`memory/trades/trades-2026-10-12.jsonl`,
59 rows), state sidecars, and cron logs.

PATH NOTE: the task template names `memory/ai-team/2026-10-12-nightly.md`, but
that path already holds tonight's MT4 nightly record (20:04). Overwriting it
would destroy another system's durable evidence, so per convention (cf.
`2026-10-09-nightly-hsi.md`) this HSI record lives at
`2026-10-12-nightly-hsi.md` and the brief JSON `memory_path` points here.

## Behavior self-audit (expected vs actual, registry §hsi)

| Check | Expected | Actual (with source) | Verdict |
|---|---|---|---|
| Decision cadence | ~28 runs 09:30–16:00 HKT | 26 decisions 01:01–07:45 UTC. 2 slots lost: 14:30 + 15:00 HKT to transient Futu timeouts (`[fetch] FAILED exit=124` 02:35 + 03:05 EDT in hsi-cron.log); cron self-skipped cleanly, recovered next slot. TRADING CRON END ×14 all signal_exit=0. Closing-auction hard block 07:45 UTC normal (next window Tue 09:35 HKT) | warn |
| Signal completeness | full 9-signal probs + weights per decision row | 26/26 rows carry 11-key signals + 10-key weights (mechanically verified); 0 missing | pass |
| No-trade band | every HOLD final_prob in [0.47, 0.53] | 26/26 HOLD, final_prob 0.4978–0.5156, avg 0.5041; 0 violations | pass |
| Fired-filled | fired CALL/PUT (trade_blocked falsy) produce fills | s1 fired 0 (nothing to fill). s5 explore forced CALL HK.HSI261016C24350000 ×1 @137 (order 8456493 SUBMITTED → filled; live in monitor `n=1 with_quotes=1` + precheck "fired signals filled: pass"). 0 fired-but-unfilled | pass |
| Explore monitor | throttles act, closes broker-confirmed | 5× MIN_HOLD_BLOCK (peak +7.3% @06:30, gave back to 0.0% @06:45) + 07:00 NO_QUOTE (auction forming) + 07:15 MIN_HOLD (−1.5%) + 07:30 MIN_HOLD (−0.7%) + 07:45 NOISE_BAND_BLOCK (−1.5%, held 1.7h < 3.0h). No close tonight — position carried | pass |
| Day P&L | journal ↔ pnl report agree | Journal: 0 closed, realized 0. `hsi-pnl.log` 03:30 EDT run OK: realized +0, unrealized −1 (bid 136 vs entry 137), net −1 HKD. 1 open | pass |
| State-journal consistency | state sidecars match journal (journal = truth) | `HK_HSI261016C24350000.json` high_water/peak 147 = journal peak 147; giveback_armed true; orphans {} ; intermarket_cache fresh; explore_budget unchanged (10-09 drought step-up still current) | pass |
| Gateway health | Futu OpenD up all session | All quote/trade contexts opened OK every run; only the 2 transient fetch timeouts above. No repeat of Friday's OpenD-down evening → no restart proposal | pass (with noted timeouts) |
| hsi-daily + hsi-decision briefs | emitted today | `brief-hsi.json` 08:36Z (warning, degraded, 26 HOLD + explore CALL live) + `decision-hsi.json` 09:12Z (overall HOLD) both present | pass |
| push-hsi 03:35 | landed | `push-hsi.log` mtime 2026-10-12 03:35:13 EDT; precheck quality hsi trusted, health hsi ok (trades_30d 17, open_positions 1 = journal). Today's 59 session rows ride tomorrow's 03:35 push (normal daily cadence) | pass |
| s1 drought | fires within calibration | 5th straight all-HOLD session (10-06→10-12; 10-05 had 18 PUT directions, 0 fires). Explore step-up (max 3/day) already active since 10-09. No backtest support → band-nudge correctly NOT triggered (§evidence ban on speculative rewrites) | warn (watch) |
| Approval executor | alive today | 10:15 picked up + reported `mt4.disable-spx500-2026-10-12` (needs-agent no-op); 11:30 + 14:00 "dashboard unreachable — skip" ×2, not a streak | pass |
| Late pipeline (adjacent) | pushes/social/FM settle | push-stocks 19:00 EDT asOf 10-12 ✓ (200/marketQuotes 4); social-signals healthy thru 00:15Z, 0 open social trades, ECON BLACKOUT ±24h CPI suppressing entries by design ✓; pull-social 403 retry storms benign, pushes succeeded ✓; FM EOD snapshot $96,306.60 (+108.74) 16:34 EDT ✓ + intraday 17/18/19:00 clean, order sync 0 pending, SIP-denial→yfinance fallback benign ✓; fm-research 18:12 pipeline done ✓ | pass with 1 adjacent warn (below) |

## What went wrong / anomalies vs baseline

1. **2/28 decision slots lost to Futu fetch timeouts (warn, self-healed).**
   exit=124 at 02:35 + 03:05 EDT (14:30/15:00 HKT slots); cron skipped the
   signal run instead of emitting a partial row, recovered next slot. Not a
   full missing hour. Same signature as Friday's single skip (04:15 UTC).
   Frequency watch: 1 Fri → 2 Mon. No allowlist fix covers the fetch path;
   owner-side retry/backoff would need a proposal — not filed (2 slots is
   below the bar; file if ≥3 in a day).
2. **s1 drought day 5 (warn, watch).** 26/26 HOLD, peak confidence 0.0234
   (no edge anywhere). Closest gate approach 0.0144. Distribution degenerate
   but stable; explore sleeve doing its job (1 forced CALL live, −1 HKD).
   No action without backtest evidence.
3. **Adjacent: regulatory-shadow 17:35 collector exit 1 (FM scope, warn).**
   COT ok 2/2, 13D partial; dashboard push rejected HTTP 400
   (`first_seen_at must not precede acceptance_at`) — dashboard-side payload
   validation, local audit intact in `runs.jsonl`. No HSI allowlist entry;
   FM nightly (20:24) owns follow-up. Recorded here only for the nightly record.
4. **Overnight carry: CALL 261016C24350000 ×1 @137, last bid 136 (−0.7%).**
   Expiry 10-16 (4 sessions of theta). System monitor owns the hold; nothing
   for the brief agent to do. CPI (Tue 08:30 ET / 20:30 HKT) lands during
   tomorrow's session — size_mult already 1.0, no blackout tonight.
5. **Benign knowns (no action):** concentration flag (100% single CALL =
   single-position arithmetic on ~137 HKD gross); sleeve engine exit 124
   (FM scope, 7th EOD); ai-team-cron.sh unquoted-expansion errors cosmetic
   (all briefs/decisions emitted); WTI/SPX MT4 items out of HSI scope
   (see `2026-10-12-nightly.md` MT4 record).
6. **decision-hsi.json self-reported snapshot conflicts** (5 items: positions
   "flat" vs exposure/health/journal openCount 1; market/health REPORT ABSENT
   vs prechecks OK; actions 12-vs-5 truncation; variant v07y vs rules v07u).
   Journal + monitor + prechecks agree the CALL is live — the snapshot reader,
   not the trading path, is at fault. No allowlist fix; noted for the snapshot
   owner. Not re-proposed as approvals (would be speculative).

## Fix attempts (allowlist only — 5 skipped, 0 applied)

| id | risk | status | before → after / reason |
|---|---|---|---|
| hsi.executions-check | safe | skipped (no-op) | approvals count=0, executions count=0, both readable → nothing APPROVED-but-unexecuted to run; nothing re-proposed |
| hsi.rebuild-state | safe | skipped | sidecar high_water/peak 147 = journal peak; orphans empty; positions match journal — no staleness trigger |
| hsi.repush | safe | skipped | quality hsi trusted, no hsi action items, 03:35 push landed; 12.6h dashboard age is normal daily-cadence intra-day lag, today's rows ride tomorrow's push — no "stale" trigger |
| hsi.band-nudge | risky | skipped | drought is real (5 sessions) but zero backtest support cited → §evidence bans the edit; explore step-up already active |
| hsi.threshold-change | manual_only | skipped | no change contemplated; nothing to propose |

Risky-fix count: 0/3. No rollback needed (nothing applied).

## Pending approvals

None. (No risky/manual_only bar met; Friday's gateway-restart proposal
expired unneeded — gateway healthy all session; nothing carried.)

## Decisions

- Day settled clean mechanically: 26 HOLD in-band + 1 filled explore CALL
  held by throttles into an overnight carry; realized 0, unrealized −1 HKD.
- behavior_status `degraded` (registry aggregate rule: cadence warn + drought
  watch + concentration warn; no critical HSI failure — not downgraded, not
  upgraded).
- Nothing applied tonight (nothing safely appliable); no new proposals.
- Tomorrow's watch (Tuesday): CPI 08:30 ET reaction + ECON BLACKOUT lift;
  s1 drought day 6 / fetch-timeout frequency (≥3 slots → file proposal);
  overnight CALL (last bid 136 vs entry 137, expiry Fri); 03:35 push carrying
  today's 59 rows.

## Quotes (evidence)

- `journal 10-12: 59 rows = 26 decision + 25 skip + 7 monitor + 1 trade; dirs 26 HOLD; final_prob 0.4978/0.5041/0.5156`
- `FIRE 06:02:15Z CALL HK.HSI261016C24350000 x1 @137 order 8456493 SUBMITTED→filled`
- `MON 06:15→07:45Z: 5× MIN_HOLD_BLOCK (peak +7.3%) + NO_QUOTE + NOISE_BAND_BLOCK (−1.5%)`
- `pnl 03:30 EDT: closed 0 open_n 1 realized 0 unrealized -1 net -1`
- `hsi-cron.log 10-12: [fetch] FAILED exit=124 ×2 (02:35, 03:05 EDT); TRADING CRON END ×14 all signal_exit=0`
- `state 261016C24350000.json: high_water 147 peak 147 giveback_armed true @06:30Z; orphans {}`
- `prechecks 00:40Z: quality trusted (fired-filled pass), health ok (hsi 1 open), actions 4 items (1 HSI concentration warn), approvals 0, executions 0`
- `adjacent: push-stocks 10-12 ✓ 200/4; FM EOD $96,306.60 +108.74 ✓; social-signals 00:15Z 0 open ECON BLACKOUT ✓; regulatory-shadow 17:35 exit 1 (push 400, local ok); fm-research 18:12 done ✓`
