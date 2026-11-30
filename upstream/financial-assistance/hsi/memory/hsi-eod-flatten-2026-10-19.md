---
title: HSI intraday-only CALLs (CLOSE_EOD) + entry-day urgency exemption — fix CALL overnight bleed
date_modified: 2026-11-18
tags: [hsi, exits, call-options, overnight-gap, eod-flatten, dte-urgency, trailing-stop]
status: active
related: [hsi-explore-fill-2026-09-04, sleeve-registry]
---

# Intraday-only CALLs (2026-10-19)

## Why
s5 CALL book −309 across 9 closes. Autopsy: 4/4 CALL STOPs (−276) share one
pattern — bought ~14:00 HKT, stopped next morning 09:30–10:00 after an
overnight gap (−30% to −60%). No CALL ever reached TAKE (same-day peaks
≤ +11%). PUTs keep overnight (gaps are their tailwind: +204/+75 winners).
PUT-only (2026-10-13) blocks CALL-lean days instead of fixing construction.

## What
- `src/hsi/position_monitor.py`: `CLOSE_EOD` — naked long CALLs
  (`s1_control`/`s5_explore` only; s2/s4 spreads excluded) flatten at the last
  afternoon run (≥15:15 HKT, inside the liquid session gate). Overrides HOLD
  only; bypasses min-hold/noise-band throttles by design; Phase-2 execution
  guards (bid>0, two-sided, spread cap) still apply. Generic confirm/journal
  paths handle it with no extra code.
- Entry-day DTE-urgency exemption: DTE-4 fills no longer insta-close within
  minutes (`dte_urgency.dte_max=4`); time-exit returns False at 0 days held →
  HOLD, so every fill gets at least one full session.
- `config/settings.yaml`: `strategy.eod_flatten_calls: {enabled:true, from_hkt:"15:15"}`.
  Revert: `enabled:false`. No variant bump (resolves v07y via combine flags;
  split pre/post by 2026-10-19 date). Re-verify CALL/PUT asymmetry at n=50.

## Evidence
Counterfactual on journals' own recorded 15:45 HKT bids: EOD exits −68 vs
actual −276 → +208. CALL book −309 → −101, s5 total +139 → +347. No lookahead
(flatten at the bid, re-enter tomorrow). Day-lean 71% vs index sign supports
keeping the lean picker; tape was −5.7%/30d (PUT edge flattered, CALL "lose
even when right" on +1.18%/+0.30% days is construction, not regime).

## Tests
`tests/test_eod_flatten.py`: 4 pass (boundaries, sleeves, kill switch, HKT
midnight crossover). Related suites pass (12 total).

## 2026-10-20: CALL explore re-opened
5 straight sessions (10-14pm→10-20) with zero fills — day-lean CALL every day,
PUT-only blocked all of them (watcher at cap 3, actual 0/day). EOD flatten was
built to contain exactly the overnight gap that caused −276 of −309, so the
hard block is now redundant: `allowed_directions` back to `["PUT","CALL"]`.
Re-block: `["PUT"]`. Re-verify at n=50.

## 2026-10-26: first live validation
CALL HK.HSI261030C23350000 (s5_explore, entry 148, DTE 4) hit CLOSE_EOD at
07:15 UTC: exited 134 vs entry 148 at P&L −9.5% → realized −14 HKD
(broker-confirmed, book flat). Prior regime was 4/4 CALLs held overnight
stopped −30% to −60% — first save, no gap carried. Session gating held again
(two pre-market CLOSE_DEFERRED + one 01:00 NO_QUOTE bid=0 correctly deferred
Friday's STOP_LOSS close into the liquid session). Idempotency guard fired once
(duplicate order suppressed). Ops note: the 07:30 UTC pnl cron snapshot
(realized −56) landed seconds before the EOD CLOSED row (07:30:08.369) and
missed the −14 leg — journal day realized = −70; read the journal, not the
snapshot, for day P&L.

## 2026-10-28: second live validation (giveback exit)
CALL HK.HSI261106C23250000 (s5_explore, entry 190, opened 2026-10-27 post-sweep,
carried overnight per entry-day exemption) closed via giveback rule: 01:00 UTC
HOLD monitor (peak +7.4%), 01:15 + 01:30 UTC CLOSE_DEFERRED (`pre_open` not in
allowed ['afternoon','morning'] — session gating on wide spreads 185/244, then
167/217), 01:45 UTC CLOSE_GIVEBACK at 197.0 (peak +7.4% gave back 50.0% >= 40%
trigger), 02:00 UTC broker-confirmed CLOSED. Realized **+7 HKD (+3.7%)**, 1 win /
0 losses. Idempotency guard fired 6x (duplicate 23250000C/23300000C submissions
blocked). Control 28/28 HOLD, final_prob 0.4974–0.5107, zero band violations.
Cross-check [[ai-team/2026-10-28-main]] + `trades/trades-2026-10-28.jsonl`.

## 2026-10-29→30: first EOD-flatten MISS, overnight hold won (+39 HKD)
s5_explore CALL HK.HSI261106C23200000 (entry 161.0, 06:00 UTC 10-29) got
CLOSE_EOD order 8524428 at 07:15 UTC but the fill never confirmed — first
EOD-flatten miss, position carried overnight (5th overnight-hold data point).
10-30: two pre-open CLOSE_STOPs correctly CLOSE_DEFERRED (`pre_open` not in
allowed sessions, wide 116-118/142-172 quotes), retried in liquid session;
position recovered to peak +47.2% (hw 237), trailing-stop CLOSE_TRAIL 02:30 UTC,
broker-confirmed CLOSED 02:45 UTC at **+24.2% (~+39 HKD)**. Resolved in favor
of holding this time — counterpoint to the 4/4 bleed pattern, not a reason to
loosen the rule (n=5: 4 bleed-saves via flatten vs 1 hold-win via miss).
Session gating + idempotency held throughout. Cross-check
[[ai-team/2026-10-30-main]] + `trades/trades-2026-10-29.jsonl` /
`trades-2026-10-30.jsonl`.

## 2026-11-02: weekend hold resolved green (+23 HKD)
s5_explore CALL HK.HSI261106C23450000 @ 143.0 (filled 07:15 UTC 10-30 Friday,
entry-day exemption) opened Monday +39.2% (hw 199, MONITOR/HOLD 02:00 UTC
11-02), trailing-stop CLOSE_TRAIL 02:15 UTC (price 166 <= 199 x 0.88,
P&L +16.1%), broker-confirmed CLOSED 02:30 UTC order 8535570 at
**+16.1% (~+23.0 HKD)**. Clean MONITOR → CLOSING → CLOSED lifecycle,
`confirmed: true`. 6th overnight-hold datapoint, 2nd winning hold in a row
(n=6: 4 bleed-saves via flatten vs 2 hold-wins via miss/weekend). Rule stands —
counterpoint, not a reason to loosen (weekend gap risk uncompensated at scale).
Book flat into Tuesday (pnl cron 08:30 UTC: closed=1, realized=23, open_n=0).
Cross-check [[ai-team/2026-11-02-main]] + `trades/trades-2026-11-02.jsonl`.

## 2026-11-04: first s1_control EOD-flatten win (+115 HKD)
s1_control CALL HK.HSI261113C24000000 x5 @ 168 (06:00 UTC clearance run,
conf 0.177 > 0.150 gate — first control fire in 12 sessions since 10-16)
flattened CLOSE_EOD at bid 191 (07:15 UTC, order 8545500), broker-confirmed
CLOSED 07:30 UTC at **+13.7% (~+115.0 HKD)**. Position path −8.3% → +6.0%
giveback-armed → +15.5% trail-active → EOD exit; re-entry cooldown then
correctly blocked the 7 remaining afternoon slots. 7th EOD-rule datapoint
(n=7: 5 flatten-saves vs 2 hold-wins; first s1_control flatten — prior
validations were s5_explore). Pnl cron 08:30 UTC snapshot (closed=0, net=0)
again raced the broker-confirmed close — journal remains source of truth.
Cross-check [[ai-team/2026-11-04-main]] + `trades/trades-2026-11-04.jsonl`.

## 2026-11-05: second s1_control conversion, trailing-stop close (+90 HKD)
s1_control CALL HK.HSI261113C24800000 x5 @ 203 (02:00 UTC = 10:00 HKT open,
order 8549722, DTE 8, delta 0.392 — second clearance in two days) rode to
+37.4% peak (high-water 279), trailing-stop CLOSE_TRAIL 05:00 UTC (price
221 <= 279 x 0.88), broker-confirmed CLOSED 05:15 UTC (order 8550591) at
**+8.9% (~+90.0 HKD)**. Gave back ~28 points from peak — the 12% trail doing
exactly what it is for, not a malfunction. Re-entry cooldown then correctly
blocked all 16 remaining afternoon slots; lunch-session CLOSE-deferrals x3
plus one one-sided quote (ask=0, transient quote artifact, resolved next
liquid cycle). 8th exit-rule datapoint (n=8: 5 flatten-saves vs 2 hold-wins
+ 1 same-day trailing-stop win; first back-to-back s1_control conversions:
11-04 EOD-flatten +115 and 11-05 trailing-stop +90 = +205 combined, both
broker-confirmed, book flat after each). Pnl cron 08:30 UTC snapshot
(closed=1, realized=90, open_n=0) agreed with the journal this time — no
EOD-flatten race, since the close confirmed 05:15 UTC well before the
snapshot. Convention stands: journal remains source of truth either way.
Cross-check [[ai-team/2026-11-05-main]] + `trades/trades-2026-11-05.jsonl`.

## 2026-11-17: scope confirmation — PUT sleeve holds overnight by design
s5_explore forced PUT (HK.HSI261127P23400000 @228, DTE 10) held overnight
at +14.9% unrealized with giveback armed at peak; EOD-flatten did not fire
— the rule is CALL-path only (overnight gaps are the PUT tailwind), so a
PUT open into the next session is correct behavior, not a missed exit.
Cross-check [[ai-team/2026-11-17-main]] + `trades/trades-2026-11-17.jsonl`.

## 2026-11-18: PUT-path resolution — overnight take-profit (+119 HKD)
The 11-17 PUT hold resolved at the +50% take rail (03:00 UTC), broker-confirmed
close 03:15 UTC at **+119 HKD (+52.2%)**, book flat — the PUT-side exit working
as designed while EOD-flatten stayed correctly silent (CALL-path only).
Cross-check [[ai-team/2026-11-18-main]] + `trades/trades-2026-11-18.jsonl`.
