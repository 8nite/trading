---
date_modified: 2026-10-16T00:45:00Z
tags: [ai-team, hsi, nightly, 2026-10-15]
status: final
related: ["[[2026-10-14-nightly-hsi]]", "[[2026-10-15-eod]]", "[[2026-10-15-nightly]]"]
---

# HSI Nightly Heal — 2026-10-15 (detail record)

Trading date Thu 2026-10-15 (ET) = full HKT session 09:30–16:00 (01:00–07:45 UTC).
Run ~20:45 EDT (00:45Z 10-16), after all late pipelines settled.
Binding: `scripts/ai-team/registry.md` (§hsi, §global) read first. Phase `nightly`:
verify the day settled cleanly, scan logs for new failures, fix ONLY via the
allowlist. Precheck executions + approvals queues EMPTY and readable (count 0)
→ nothing APPROVED-but-unexecuted to run, nothing to re-propose.
Daytime state carried by `brief-hsi.json` (10-15, 08:36Z, "HSI clean: 28/28 HOLD
in band, flat book, no faults") + `decision-hsi.json` (09:03Z, HOLD/uncontested)
+ journal (`hsi/memory/trades/trades-2026-10-15.jsonl`, 56 rows), state sidecars,
cron logs.

PATH NOTE: the task template names `memory/ai-team/2026-10-15-nightly.md`, but
that path already holds tonight's MT4 nightly record (20:06). Overwriting it
would destroy another system's durable evidence, so per convention (cf.
`2026-10-14-nightly-hsi.md`, `2026-10-15-nightly-fm.md`) this HSI record lives at
`2026-10-15-nightly-hsi.md` and the brief JSON `memory_path` points here.

## Behavior self-audit (expected vs actual, registry §hsi)

| Check | Expected | Actual (with source) | Verdict |
|---|---|---|---|
| Decision cadence | ~28 runs 09:30–16:00 HKT; missing hour = anomaly | **28/28 slots, all `signal_exit=0`**: 12 ENDs 21:00–23:45 EDT 10-14 + 16 ENDs 00:00–03:45 EDT 10-15. **Zero `[fetch] FAILED (exit=124)`** in-session (last occurrence 10-14 03:05). Improvement streak: 7 lost (10-13) → 1 lost (10-14) → 0 lost (10-15) | pass |
| Signal completeness | full 9-signal probs + weights per decision row | 28/28 rows carry 11-key signals (model/ta/macro/fundamental/volatility/flow/news/intermarket/intraday/futures/econ_events — 9 base + futures/econ upgrades) + 10-key weights (mechanically verified) | pass |
| No-trade band | every HOLD final_prob in [0.47, 0.53] | **28/28 HOLD, range 0.4959–0.5094, avg 0.5004**; 0 violations. Deepest no-edge day this week (max conf 0.015) | pass |
| Fired-filled | fired CALL/PUT (trade_blocked falsy) produce fills | s1 fired 0 (all HOLD; conf 0.0014–0.015, no conviction). Precheck quality `fired signals filled` pass. 0 fired-but-unfilled | pass |
| State-journal consistency | state sidecars match journal (journal = truth) | orphans {}; intermarket_cache fresh 03:45; explore_budget unchanged; 0 open positions, no sidecar drift | pass |
| Day P&L | journal ↔ pnl report agree | Journal: 0 closed, flat. `hsi-pnl.log` 03:30 EDT run OK exit=0 (`[pnl] OK`, telegram sent, realized 0 / unrealized 0 / net 0) | pass |
| hsi-daily + hsi-decision briefs | emitted today | `brief-hsi.json` 04:37 EDT (clean) + `decision-hsi.json` 05:03 EDT (HOLD 0.65, uncontested, "no tradable calls — nothing to challenge") | pass |
| push-hsi 03:35 | landed | `push-hsi.log` mtime 03:35, tail all ✓ pushes; precheck quality hsi trusted, health hsi ok (trades_30d 16, open_positions 0 = journal flat). Today's 56 session rows ride tomorrow's 03:35 push (normal daily cadence) | pass |
| Distribution / band-nudge | degenerate ≥5 sessions + backtest → band-nudge | 28/28 HOLD is a single-session read (yesterday 16H/10C). No 5-session degeneracy, no backtest evidence → `hsi.band-nudge` correctly NOT triggered (§evidence ban on speculative rewrites) | pass (watch) |
| Approval executor | alive today | Runs through 20:30 EDT (incl. tonight's FM items, all reported ok); zero `dashboard unreachable` skips | pass |
| Late pipeline (adjacent) | pushes/social/FM settle | push-stocks 19:00 asOf 10-15 ✓ (200/marketQuotes 4); social-signals healthy thru 00:15Z, 0 open social trades; fm-research 18:12 pipeline done; FM regshadow exit-1 4th day + MiroFish stale + sleeve-124 4th day — all FM scope, FM nightly owns | pass with adjacent FM-owned fails (out of scope) |

## What went wrong / anomalies vs baseline

1. **Nothing HSI-owned went wrong.** First fully clean session in 3 days: full
   cadence, full signal completeness, band respected, book flat, pnl cron green,
   pushes landed. The 10-13 fetch-stagger symptom (7 lost slots) has decayed to
   zero without any agent-applied fix — no filing basis remains (§global-4).
2. **28/28 HOLD (pure no-edge day).** Not a fault: final_prob avg 0.5004 is the
   tightest to 0.50 this week, and the decision agent independently adjudicated
   HOLD/uncontested. Single session only → watch item for the degeneracy counter
   (needs ≥5 sessions + backtest before any band action).
3. **28 `skip` companion rows, all `reason_code NO_EDGE`.** Expected companions
   to no-edge decisions, not faults.
4. **Adjacent, out of HSI scope (carried by reference):** FM regshadow HTTP 400
   4th day, MiroFish heartbeat stale, sleeve exit-124 4th day (FM nightly owns,
   approvals filed there); MT4 SPX-rollback still pending human review (MT4
   nightly owns). None drive HSI `behavior_status`.
5. **Benign knowns (no action):** ai-team-cron.sh unquoted-expansion quoting
   errors cosmetic (all briefs/decisions emitted); Alpaca SIP-403→yfinance
   fallbacks (FM scope); pull-social stock-403 retry bursts benign (pushes
   succeeded); `pnl_cumulative_duplicate_close_skipped` + `telegram_skipped
   (mode never)` infos in hsi-cron are normal flat-book paths.

## Fix attempts (allowlist only — 0 applied)

- `hsi.executions-check` (safe): **skipped** — approvals + executions queues both
  readable, count 0. Nothing APPROVED-but-unexecuted to run (today's approved
  FM/MT4 items all executor-reported needs-agent; none HSI, none mechanically
  safe for this agent).
- `hsi.rebuild-state` (safe): **skipped** — no trigger (orphans {}, journal/state
  agree, no stale sidecar).
- `hsi.repush` (safe): **skipped** — no trigger (push-hsi 03:35 landed;
  dashboard hsi trusted/ok, open_positions=0 correct).
- `hsi.band-nudge` (risky): **skipped** — trigger absent (single all-HOLD
  session ≠ ≥5-session degeneracy; no backtest evidence).
- Risky-fix count: **0/3** (budget untouched).

## Pending approvals (this run)

None. Clean session, no fault with an allowlisted risky/manual action, and no
re-proposal basis for expired HSI items (fetch symptom at zero).

## Quotes (evidence)

- `TRADING CRON END: 2026-10-15 03:45:30 EDT | signal_exit=0` (16/16 on-date;
  12/12 prior-evening; last `[fetch] FAILED` = 10-14 03:05)
- `{"prob_up": 0.4985000188119907, "threshold": 0.53, "direction": "HOLD",
  "reason": "no_edge (prob=0.499)" ... "signal_run_done"}` (final slot 07:45Z)
- `Hard block: closing auction forming, wild moves / next_window: Fri 09:35 HKT`
  (normal session-close gate)
- `[2026-10-15 03:30:07 EDT] [pnl] OK / PNL CRON END ... exit=0`
- `Realized: +$0 HKD / Unrealized: +$0 HKD / Net: +$0 HKD`
- `push-hsi.log mtime 2026-10-15 03:35` + tail all ✓
- `HSI clean: 28/28 HOLD in band, flat book, no faults` (brief-hsi.json headline)
- `[2026-10-15 20:30:09 EDT] reported: fm.mirofish-heartbeat-20261015n ->
  {"ok":true...}` (executor alive today)
