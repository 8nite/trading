---
date_modified: 2026-10-17T00:41:21Z
tags: [ai-team, hsi, nightly, 2026-10-16]
status: final
related: ["[[2026-10-15-nightly-hsi]]", "[[2026-10-16-nightly]]", "[[2026-10-16-nightly-fm]]", "[[2026-10-16-eod]]"]
---

# HSI Nightly Heal — 2026-10-16 (detail record)

Trading date Fri 2026-10-16 (ET) = full HKT session 09:00–15:45 (01:00–07:45 UTC).
Run ~20:41 EDT (00:41Z 10-17), after all late pipelines settled.
Binding: `scripts/ai-team/registry.md` (§hsi, §infra, §global) read first. Phase
`nightly`: verify the day settled cleanly, scan logs for new failures, fix ONLY
via the allowlist. Precheck executions + approvals queues EMPTY and readable
(count 0, no `error` key) → nothing APPROVED-but-unexecuted to run, nothing to
re-propose. Daytime state carried by `brief-hsi.json` (10-16, 08:37Z, "HSI Fri:
full 28-run cadence, 7 gated CALLs, flat book, +0 HKD") + `decision-hsi.json`
(09:02Z, HOLD/uncontested) + journal
(`hsi/memory/trades/trades-2026-10-16.jsonl`, 56 rows), state sidecars, cron logs.
Yesterday's HSI nightly (2026-10-15, fully clean) + today's FM morning/main/eod
briefs + MT4 nightly (2026-10-16, broken on SPX gate) read; nothing
already-applied re-fixed.

PATH NOTE: the task template names `memory/ai-team/2026-10-16-nightly.md`, but
that path already holds tonight's MT4 nightly record (20:05). Overwriting it
would destroy another system's durable evidence, so per convention (cf.
`2026-10-14-nightly-hsi.md`, `2026-10-15-nightly-hsi.md`,
`2026-10-16-nightly-fm.md`) this HSI record lives at
`2026-10-16-nightly-hsi.md` and the brief JSON `memory_path` points here.
(Same redirect as 10-13/14/15 — task-template path bug, carried.)

## Behavior self-audit (expected vs actual, registry §hsi)

| Check | Expected | Actual (with source) | Verdict |
|---|---|---|---|
| Decision cadence | ~28 runs 09:30–16:00 HKT; missing hour = anomaly | **28/28 slots 01:00–07:45 UTC (09:00–15:45 HKT), all `signal_exit=0`, 28 `signal_run_done` in-session. Zero `[fetch] FAILED (exit=124)`**, zero Traceback/ERROR in 01:00–07:45 UTC window | pass |
| Signal completeness | full 9-signal probs + weights per decision row | 28/28 rows carry 11-key signals (9 base + futures/econ upgrades) + 10-key weights (mechanically verified; sample: model 0.6642 … futures 0.688) | pass |
| No-trade band | every HOLD final_prob in [0.47, 0.53] | **21/21 HOLD inside band** (range 0.5026–0.5283, avg 0.5179); 0 violations | pass |
| Fired-filled | fired CALL/PUT (trade_blocked falsy) produce fills | **7 CALL decisions 04:00–05:30 UTC (12:00–13:30 HKT), fp 0.5305–0.5545, trade_blocked=false, 0 fills.** All 7 suppressed by design gates: conviction conf 0.0445–0.0871 < 0.150 AND time-window blocks → 7 `CONVICTION_LOW` skips. Dashboard `fired signals filled` = pass; decision agent adjudicated HOLD ("nothing fired") | warn (gated-by-design, no execution fault) |
| State-journal consistency | state sidecars match journal (journal = truth) | orphans {}; intermarket_cache fresh 03:45 EDT; no live position files; 0 open positions | pass |
| Day P&L | journal ↔ pnl report agree | Journal: 0 closed, flat. `hsi-pnl.log` 03:30 EDT run OK exit=0 (telegram code 0, realized 0 / unrealized 0 / net 0) | pass |
| hsi-daily + hsi-decision briefs | emitted today | `brief-hsi.json` 08:37Z (degraded on the gated-fired warn, fully analyzed) + `decision-hsi.json` 09:02Z (HOLD 0.65, uncontested) | pass |
| push-hsi 03:35 | landed | `push-hsi.log` mtime 03:35:06 EDT today, tail all ✓; quality hsi trusted, health hsi ok (trades_30d 15, open_positions 0 = journal flat). Today's 56 session rows ride tomorrow's 03:35 push (normal daily cadence) | pass |
| Distribution / band-nudge | degenerate ≥5 sessions + backtest → band-nudge | No-trade streak continues (10-09 27H, 10-12 26H, 10-13 17H fetch-hit, 10-14 16H/10C, 10-15 28H, 10-16 21H/7C gated) but sessions are NOT degenerate — leans present (7 CALLs today, 10 on 10-14), band respected, decision agent uncontested HOLD. No backtest evidence → `hsi.band-nudge` correctly NOT triggered (§evidence ban on speculative rewrites) | pass (watch) |
| Approval executor | alive today | Runs through 20:30 EDT (tonight's FM regshadow + mirofish items, all reported ok); zero `dashboard unreachable` skips | pass |
| k8s infra (§infra) | 0 unexpected restarts trading + algotrade | trading 16 pods + algotrade 5 pods, **all restartCount=0**, Running/Succeeded; no firing-alert evidence in scope | pass |
| Late pipeline (adjacent) | pushes/social/FM settle | push-stocks 19:00 asOf 10-16 ✓ (200/marketQuotes 4); social-signals healthy thru 00:15Z (traces + state pushed every 30min, 0 open social trades); FM eod snapshot flushed (equity $96,237.02, sleeve exit-124 non-fatal — FM scope, FM nightly owns); futures-poll 20:30 session=closed clean | pass with adjacent FM-owned notes (out of scope) |

## What went wrong / anomalies vs baseline

1. **7 fired-but-unfilled CALLs (literal registry warn, gated-by-design).** 12:00–13:30
   HKT conviction window (fp up to 0.5545) produced direction-CALL rows with
   `trade_blocked=false`, yet no orders: conviction gate (max conf 0.0871 <
   0.150) + time-window blocks (4x lunch absolute, 3x outside-windows per daily
   brief) suppressed all 7 before execution. This is the guards working, not an
   execution fault — dashboard detector passes, decision agent agrees. Carried
   as `warn` (matches hsi-daily `behavior_status: degraded`); no allowlist fix
   exists for "guards correctly fired," and inventing one would violate
   §evidence. Per registry aggregate rule (any warn → degraded), behavior stays
   **degraded**, not broken.
2. **28 skip companions: 21 NO_EDGE + 7 CONVICTION_LOW.** Expected companions to
   the decisions above, not faults. Session avg final_prob 0.5179 — a lean-up
   day vs 10-15's 0.5004 dead-flat, but still sub-gate throughout.
3. **Quality overall `degraded` on MT4 `signal-api unreachable`.** Known detector
   artifact (probes a dead external route; MT4 nightly verified in-cluster
   `/healthz` → 200 and full ingest→publish→ack→sync path live today). HSI
   source itself `trusted`. Out of HSI scope; carried by reference.
4. **Adjacent, out of HSI scope (carried by reference):** dashboard action items
   `fm-mirofish-heartbeat` (4h stale) + `exposure-concentration` (INGR 52% /
   NFG 42%) — both FM scope, FM nightly owns; no HSI allowlist entry covers
   them. FM sleeve exit-124 5th day + regshadow exit-1 (schedule13d 400) 5th
   day — FM scope. MT4 SPX-rollback still pending human review — MT4 owns.
   None drive HSI `behavior_status`.
5. **Benign knowns (no action):** ai-team-cron.sh unquoted-expansion quoting
   errors (`mt4-daily.sh:55/64`, `mt4-decision.sh:60`, `ai-team-common.sh:204`)
   cosmetic — all of today's briefs/decisions emitted (mt4×2, FM×3, hsi×2);
   Alpaca SIP-403→yfinance fallbacks (FM scope); pull-social stock-403 retry
   bursts benign (pushes succeeded); `time_window_blocked: closing auction`
   + `pnl_cumulative_duplicate_close_skipped` + `telegram_skipped (mode never)`
   infos in hsi-cron are normal session-close/flat-book paths.

## Fix attempts (allowlist only — 0 applied)

- `hsi.executions-check` (safe): **skipped** — approvals + executions queues both
  readable, count 0. Nothing APPROVED-but-unexecuted to run (today's approved
  FM/MT4 items all executor-reported needs-agent; none HSI, none mechanically
  safe for this agent).
- `hsi.rebuild-state` (safe): **skipped** — no trigger (orphans {}, journal/state
  agree, intermarket_cache fresh 03:45, no stale sidecar).
- `hsi.repush` (safe): **skipped** — no trigger (push-hsi 03:35 landed;
  dashboard hsi trusted/ok, open_positions=0 correct).
- `hsi.band-nudge` (risky): **skipped** — trigger absent (leans present across
  sessions, no ≥5-session degeneracy; no backtest evidence; §evidence ban).
- Risky-fix count: **0/3** (budget untouched).

## Pending approvals (this run)

None. Gated-fired warn has no allowlisted risky/manual action (guards working
as designed), and no re-proposal basis for expired HSI items (fetch symptom at
zero 2nd day).

## Quotes (evidence)

- `TRADING CRON END: 2026-10-16 03:45:29 EDT | signal_exit=0` (16/16 on-date;
  12/12 prior-evening; last `[fetch] FAILED` = 10-14 03:05)
- `{"prob_up": 0.5077352228087746, "threshold": 0.53, "direction": "HOLD",
  "reason": "no_edge (prob=0.508)" ... "signal_run_done"}` (final slot 07:45Z)
- `Hard block: closing auction forming, wild moves / next_window: Mon 09:35 HKT`
  (normal session-close gate)
- CALL row sample: `04:45Z CALL fp=0.5542 blocked=False block_reason='No
  economic events in window' size_mult=1.0 conf=0.0867` → `CONVICTION_LOW` skip
- `[2026-10-16 03:30:05 EDT] [pnl] OK / PNL CRON END ... exit=0`;
  `Realized: +$0 HKD / Unrealized: +$0 HKD / Net: +$0 HKD`
- `futures_polled ask=24109.0 bid=24101.0 ... last=24112.0 session=closed`
  (20:30 poll clean)
- `HSI Fri: full 28-run cadence, 7 gated CALLs, flat book, +0 HKD`
  (brief-hsi.json headline)
- `[2026-10-16 20:30:05 EDT] reported: fm.mirofish-heartbeat-20261016n ->
  {"ok":true...}` (executor alive today)
