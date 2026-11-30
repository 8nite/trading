---
date_modified: 2026-10-08T00:45:00Z
tags: [ai-team, daily-brief, hsi, nightly, 2026-10-07, settlement, stale-order]
status: completed
related: [brief-hsi-nightly, hsi-decision-cadence, no-trade-band, fired-unfilled, push-hsi, stale-order-review]
---

# HSI Nightly Heal Brief — 2026-10-07 (Wednesday live session)

Phase: nightly · System: hsi · Run ~20:40–20:48 EDT (2026-10-08T00:40–00:48Z).
Prechecks read: quality / actions / health / approvals / executions (all generated
2026-10-08T00:40Z). Daytime baseline: `brief-hsi.json` 04:37 EDT
(`status=warning`, `behavior_status=degraded`: 28/28 HOLD runs, explore PUT
rotation — giveback close −4 HKD + fresh forced PUT opened-and-filled, stale CALL
carried into 4th session) + `decision-hsi.json` 05:03 EDT (overall HOLD ×3 legs).
This note verifies the evening settlement against that baseline.
Brief JSON: `/home/herbert/financial-assistance/.ai-team/brief-hsi-nightly.json`

**Path note:** the task template names `memory/ai-team/2026-10-07-nightly.md`, but that
path holds the MT4 nightly record by repo convention (written 00:06Z; cf. 10-01/02/05/06,
where plain `-nightly.md` is MT4, HSI uses the `-hsi` suffix, FM uses `-nightly-fm.md`).
Per that precedent this HSI record lives at `2026-10-07-nightly-hsi.md` and
`memory_path` in the brief JSON points here — nothing was overwritten.

**Verdict: status=warning · behavior_status=degraded** — the full HKT session settled
cleanly on mechanics (28/28 decision runs 01:00–07:45 UTC, zero gaps, 28/28 full
11-key-signal + 10-key-weight rows, 0 band violations, 0 error-level HSI log lines,
signal/monitor/pnl crons all exit 0, push-hsi 03:35 landed, both daytime briefs
emitted, sidecars match journal, pnl realized +0 / unrealized −12 / net −12).
`degraded` is carried for exactly one live warning: the stale explore CALL order
8407749 (SUBMITTED 10-01, zero journal mentions again today) enters its fifth live
session Thursday with expiry 10-09 now 2 days out. No fix applied (nothing in the
HSI allowlist triggered); the daytime manual_only approval
(`hsi.appr-stale-call-2026-10-07`, expires 2026-10-08T08:37:03Z) was consumed by the
executor as a needs-agent no-op with no evidenced human action and is still live —
NOT re-proposed (no duplicate; lapse ≠ rejection, and it has not lapsed).

## Behavior self-audit (expected vs actual, registry §hsi + nightly heal)

| Check (registry expectation) | Expected | Actual (nightly verify) | Verdict |
|---|---|---|---|
| Decision cadence (~28 runs, no missing hour) | ~28 runs 09:30–16:00 HKT | 28 decision rows 01:00–07:45 UTC every ~15 min, zero gaps; journal 69 rows (28 decision + 27 skip + 13 monitor + 1 trade) | pass |
| Signal completeness (full 9-signal probs + weights) | every decision row full | 28/28 carry 11-key signals + 10-key weights (stable superset; registry 9-signal wording stale, noted before) | pass |
| No-trade band [0.47, 0.53] | every HOLD in-band | 28/28 HOLD range 0.4895–0.4986, avg 0.4926; 0 out-of-band | pass |
| Fired→filled | fired (unblocked) signals produce fills | 0 s1_control fires (28 HOLD); explore PUT 8438042 fired-and-filled same session (SUBMITTED 06:00 UTC → monitored 13/13 legs); dashboard `fired signals filled` = pass | pass |
| Explore rotation (daytime) | — | Giveback close P24050000 broker-confirmed −4 HKD (−1.9%); forced PUT P24000000 ×1 @206 opened, filled, monitored 13/13 HOLD legs, close −4.9% (bid 196/ask 200, DTE 9, within [25%,+50%] bands; improved −10.7% → −4.9% into close) | pass (as designed) |
| Fired-but-unfilled, carried | — | s5 explore CALL 8407749 (SUBMITTED 10-01 06:00 UTC) still open: `grep -c C24600000\|8407749` on today's journal = 0 (rc=1), no fill/cancel row, no monitor leg, no CALL sidecar — unfilled through a fourth live session | warn (carried, approval still live) |
| State sidecars match journal | positions match journal | P24000000 sidecar peak 196.0 = journal close bid 196 (updated 07:45 UTC); orphans `{}`; CALL correctly has no sidecar; intermarket_cache fresh | pass |
| push-hsi 03:35 landed | landed | file mtime 03:35:09 EDT; tail `3484 trades, 3 state files, 400 iv/sentiment, 63 skipped (checkpoint)` ✓ | pass |
| Daytime briefs emitted | hsi-daily + hsi-decision | `brief-hsi.json` 04:37 EDT (warning/degraded, 10 checks) + `decision-hsi.json` 05:03 EDT (overall HOLD ×3 legs) present | pass |
| Log health | no new ERROR/FAIL/Traceback | 0 error-level lines dated 10-07 across hsi-cron/hsi/monitor/pnl (grep ERROR/Traceback empty); signal/monitor/pnl crons all exit 0; 07:45 closing-auction hard block = normal EOD; `time_window_blocked` warning is the designed EOD gate, not a fault | pass |
| Dashboard prechecks (00:40Z) | — | quality `trusted` (all 6 incl. hsi 4/4, ageHours 12.7); health `ok` (hsi 18 trades/30d, 2 open journal-view); actions 6 items (4 MT4-scope + exposure-concentration info + open-price info — HSI cited only inside concentration: C24600000 50% / P24000000 50% of HSI gross, watch only); approvals 0; executions 0, all readable | pass |
| Open P&L | sane | pnl run 07:30 UTC: realized +0 (no closes), unrealized −12, net −12; broker-confirmed open = 1 (PUT P24000000); dashboard open_positions=2 is journal-view (includes SUBMITTED CALL) | pass with stale-CALL warn |
| Approval-executor alive today | alive, no all-day death | 04:45 EDT run picked up `hsi.appr-stale-call-2026-10-07` + reported ok (needs-agent); 10:15 + 16:45 runs likewise for MT4/FM items. No `dashboard unreachable` streak (isolated 10-02/10-04 skips only) | pass |
| Late pipeline (adjacent) | eod/shadow/research/pushes/social land | FM EOD snapshot failed exit=124 but **backfilled by FM nightly** (applied 00:22–00:23Z, verified); push-stocks 19:00 (`2026-10-07`, 200 + marketQuotes 4) ✓; social-signals healthy thru 00:15Z (pushes ok, 0 open social trades) ✓; pull-social HTTP 403 storms benign, pushes ok ✓; futures-poll 20:30 live (HK.HSI2610 23962.0 pre_open) ✓ | pass |
| MT4 cross-check | healthy | per 10-07 MT4 nightly: day settled (poll empty), store RAM-only DAY 3 CRITICAL + SPX gate CRITICAL (MT4 scope, cross-note only) | pass with cross-note |
| signal-api /healthz | ok | Direct `/api/healthz` probe 404 (same wrong-path note as 10-06 nightly; dashboard detectors report mt4 `ok`, engine serving, stale_symbols=0) | warn (info severity, verification gap) |
| ai-team cron scripts | briefs emit cleanly | Same cosmetic errors as 10-05/10-06 notes (`mt4-daily.sh:55`, `mt4-decision.sh:60`, `ai-team-common.sh:204` unquoted expansions). All of today's briefs still emitted | warn (info severity) |

## What went wrong / anomalies vs baseline

1. **Stale fired-but-unfilled CALL into Thursday (carried, NOT re-proposed):** order
   8407749 (HK.HSI261009C24600000 ×1, est 190 HKD) SUBMITTED since 2026-10-01 06:00 UTC —
   placed into the closed holiday market, then untouched through four full live
   sessions (0 journal mentions on 10-02, 10-05, 10-06, and again 10-07; no fill, no
   cancel, no monitor leg). Dashboard `open_positions=2` is journal-view (includes the
   SUBMITTED CALL); broker-confirmed open is 1 (PUT). A Thursday-open fill could land
   far from the stale 190 HKD ask, and expiry 10-09 is now 2 days out. The daytime
   `hsi.appr-stale-call-2026-10-07` was approved-consumed by the executor at 04:45 EDT
   and reported `executed:true`, but the executor result was `needs-agent` (no
   mechanical mapping, no order-state change evidenced, no human decision recorded).
   The approval is still live until 2026-10-08T08:37:03Z (~8h) → re-proposing tonight
   would be duplicate spam, so it is carried by reference only. Nothing
   auto-cancelled: order lifecycle is outside the HSI fix allowlist.
2. **Explore rotation settled as designed (no action):** yesterday's fresh PUT P24050000
   was giveback-closed −4 HKD (−1.9%, broker-confirmed) and replaced same session by
   forced PUT P24000000 @206 (order 8438042), which printed 13/13 monitor HOLD legs and
   closed at −4.9% (bid 196), DTE 9, inside trail bands. Sidecar peak 196.0 matches
   journal. This is the explore sleeve working, not a fault.
3. **28/28 HOLD, day-lean PUT (not degenerate):** range 0.4895–0.4986 (width 0.0091),
   avg 0.4926 — the no-trade policy working on a no-edge day, not a funnel failure.
   No band-nudge trigger (needs ≥5 degenerate sessions + backtest support; neither met).
4. **Benign knowns (no action):** CNH=X empty 3× with clean NEUTRAL fallback (daytime
   note); Alpaca SIP denial → yfinance fallback (FM scope); pull-social 403 storms with
   all pushes succeeding; fm-mirofish forecast 502 (5th day, sidecar-only, out of HSI
   scope); ai-team cron cosmetic quoting errors (briefs still emitted).
5. **MT4/FM cross-scope (no HSI action):** MT4 store RAM-only DAY 3 + SPX gate (MT4
   nightly owns); FM eod-124 recovered via backfill (FM nightly owns).

## Fix attempts (allowlist only — all skipped, 0 applied)

| id | risk | status | before → after / reason |
|---|---|---|---|
| hsi.rebuild-state | safe | skipped (verified, no-op) | sidecars consistent with journal (P24000000 peak 196.0 = close bid; orphans {} empty; intermarket_cache fresh); daytime brief already skipped on same grounds |
| hsi.repush | safe | skipped (verified, no-op) | dashboard hsi fresh (health ok, quality trusted 4/4, push-hsi 03:35 landed); daytime brief already skipped on same grounds |
| executions-precheck | safe | skipped (no-op) | approvals count=0, executions count=0, both readable (no `error` gap) → nothing APPROVED-but-unexecuted in queue; the one approved item arrived via executor log (04:45 needs-agent, still live till 08:37Z) — not executable by agent, not re-proposed |
| hsi.band-nudge | risky | not applicable | distribution not degenerate (see anomaly 3); no backtest evidence cited |
| hsi.threshold-change | manual_only | not proposed | no change >0.02 warranted; band intact |

Risky-fix count this run: 0/3 (untouched). No rollback needed (nothing applied).

## Pending approvals (new tonight)

None. The single live item (`hsi.appr-stale-call-2026-10-07`, manual_only, expires
2026-10-08T08:37:03Z) was filed by the daytime brief and is still unexpired —
re-proposing it here would duplicate an open human task. Lineage: 10-02 proposal →
expired 10-03 undecided → 10-05 proposal → expired 10-06 undecided → 10-06 daytime →
executor-consumed needs-agent → 10-06 nightly re-proposal → expired undecided →
10-07 daytime proposal → executor-consumed 04:45 EDT needs-agent → live now.

## Decisions

- No autonomous order action tonight (outside allowlist; SIMULATE venue anyway).
- Day settled clean mechanically: 28/28 HOLD, explore rotation filled-and-monitored,
  0 band violations, 0 error lines, all crons exit 0, pushes + briefs landed.
- `behavior_status=degraded` carried solely on the stale-CALL warn (registry aggregate
  rule — not downgraded for familiarity; DTE now 2).
- Tomorrow (Thu 10-08 HKT): watch fresh PUT P24000000 (−4.9% at close, DTE 9) for
  trail/quote behavior, and whether the stale CALL finally resolves, expires
  naturally 10-09, or gets the human decision the live approval requests.

## Quotes (evidence)

- `journal 10-07: 69 rows (28 decision + 27 skip + 13 monitor + 1 trade); decisions 01:00–07:45 UTC, all HOLD 0.4895–0.4986 avg 0.4926`
- `trade 06:00:37Z: s5_explore PUT HK.HSI261016P24000000 x1 est 206 order 8438042 SUBMITTED [forced]`
- `monitor close 07:45Z: P24000000 bid 196 ask 200 pnl -4.9% DTE 9 held 0d; sidecar peak 196.0`
- `grep -c 'C24600000\|8407749' trades-2026-10-07.jsonl → 0 (rc=1)`
- `pnl 07:30Z: realized +0, unrealized -12, net -12, open_n=1`
- `push-hsi mtime 03:35:09 EDT; tail: 3484 trades, 3 state files, 400 iv/sentiment, 63 skipped (checkpoint)`
- `brief-hsi.json 04:37 EDT (warning/degraded) + decision-hsi.json 05:03 EDT present`
- `grep ERROR|Traceback hsi-cron/hsi logs dated 10-07 → empty; signal/monitor/pnl exit 0`
- `futures-poll 20:30: HK.HSI2610 23962.0 pre_open`
- `prechecks 00:40Z: quality trusted, health ok, actions 6 items (MT4/concentration), approvals 0, executions 0`
- `executor 04:45: executing hsi.appr-stale-call-2026-10-07 → needs-agent → reported ok`
