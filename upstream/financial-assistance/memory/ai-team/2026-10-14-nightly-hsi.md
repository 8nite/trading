---
date_modified: 2026-10-15T00:41:24Z
tags: [ai-team, hsi, nightly, 2026-10-14]
status: final
related: ["[[2026-10-13-nightly]]", "[[2026-10-14-main]]", "[[2026-10-14-eod]]"]
---

# HSI Nightly Heal — 2026-10-14 (detail record)

Trading date Wed 2026-10-14 (ET) = full HKT session 09:30–16:00 (01:01–07:45 UTC).
Run ~20:41 EDT (00:41Z 10-15), after all late pipelines settled.
Binding: `scripts/ai-team/registry.md` (§hsi, §global) read first. Phase `nightly`:
verify the day settled cleanly, scan logs for new failures, fix ONLY via the
allowlist. Precheck executions + approvals queues EMPTY and readable (count 0)
→ nothing APPROVED-but-unexecuted to run, nothing to re-propose.
Daytime state carried by `brief-hsi.json` (10-14, 08:36Z, warning) +
`decision-hsi.json` (09:12Z... actually 05:01 EDT) + journal
(`hsi/memory/trades/trades-2026-10-14.jsonl`, 61 rows), state sidecars, cron logs.

PATH NOTE: the task template names `memory/ai-team/2026-10-14-nightly.md`, but
that path already holds tonight's MT4 nightly record (20:02). Overwriting it
would destroy another system's durable evidence, so per convention (cf.
`2026-10-12-nightly-hsi.md`, `2026-10-14-nightly-fm.md`) this HSI record lives at
`2026-10-14-nightly-hsi.md` and the brief JSON `memory_path` points here.

## Behavior self-audit (expected vs actual, registry §hsi)

| Check | Expected | Actual (with source) | Verdict |
|---|---|---|---|
| Decision cadence | ~28 runs 09:30–16:00 HKT; missing hour = anomaly | 26 decisions 01:15–07:45 UTC. 1 slot lost: 15:00 HKT to transient Futu fetch timeout (`[fetch] FAILED (exit=124)` 03:05 EDT in hsi-cron.log, same :00/:30-exclusive signature as 10-13); cron self-skipped cleanly, recovered next slot. 15× TRADING CRON END all signal_exit=0. Closing-auction hard block 07:45 UTC normal (next window Thu 09:35 HKT) | warn (single recovered skip, not a missing hour) |
| Signal completeness | full 9-signal probs + weights per decision row | 26/26 rows carry 11-key signals + 10-key weights (mechanically verified); 0 missing | pass |
| No-trade band | every HOLD final_prob in [0.47, 0.53] | 16/16 HOLD, final_prob 0.5024–0.5280 band subset; full-day range 0.5024–0.5541, avg 0.5244; 0 violations | pass |
| Fired-filled | fired CALL/PUT (trade_blocked falsy) produce fills | s1 fired 0: all 10 CALL directions conviction-gated (conf max 0.092 < 0.150 gate → CONVICTION_LOW skips, correct). s5 explore: no new fire; overnight PUT stopped out broker-confirmed (see below). 0 fired-but-unfilled | pass |
| Explore monitor / stops | throttles act, closes broker-confirmed | Overnight PUT HK.HSI261023P24150000 ×1 @204: 6× HOLD (trough −20.6%), 02:45 UTC CLOSING/CLOSE_STOP (−34.3% ≤ −25% stop, slippage −9.3pp), 03:00 UTC CLOSED broker-confirmed, realized −70 HKD. Stop worked as designed. Flat overnight, 0 open | pass |
| Day P&L | journal ↔ pnl report agree | Journal: 1 closed, realized −70. `hsi-pnl.log` 03:30 EDT run OK exit=0 (`[pnl] OK`, telegram sent, realized −70 / unrealized 0 / net −70). Yesterday's telegram-timeout exit=1 did NOT recur | pass |
| State-journal consistency | state sidecars match journal (journal = truth) | orphans {}; no stale sidecar for the closed 261023P (correct — closed needs none); intermarket_cache fresh 03:45; explore_budget unchanged (10-09 drought step-up still current) | pass |
| hsi-daily + hsi-decision briefs | emitted today | `brief-hsi.json` 04:37 EDT (asOf 10-14, warning) + `decision-hsi.json` 05:01 EDT both present | pass |
| push-hsi 03:35 | landed | `push-hsi.log` mtime 2026-10-14 03:35:09 EDT; precheck quality hsi trusted, health hsi ok (trades_30d 17, open_positions 0 = journal flat). Today's 61 session rows ride tomorrow's 03:35 push (normal daily cadence) | pass |
| s1 drought / distribution | fires within calibration; degenerate ≥5 sessions + backtest → band-nudge | 16 HOLD / 10 CALL — not degenerate (CALL side present, gated on conviction not band). No backtest support → `hsi.band-nudge` correctly NOT triggered (§evidence ban on speculative rewrites) | pass (watch) |
| Approval executor | alive today | Runs through 20:30 EDT (incl. tonight's FM/MT4 items, all reported); zero `dashboard unreachable` skips today | pass |
| Late pipeline (adjacent) | pushes/social/FM settle | push-stocks 19:00 asOf 10-14 ✓ (200/marketQuotes 4); social-signals healthy thru 00:15Z, 0 open social trades; pull-social 403 retry storms benign, pushes succeeded; fm-research 18:11 pipeline done; FM EOD snapshot FAILED exit=124 (FM scope, FM nightly owns — recorded as adjacent anomaly only) | pass with 1 adjacent FM-owned fail (below) |

## What went wrong / anomalies vs baseline

1. **1/28 decision slot lost to Futu fetch timeout (warn, self-healed).**
   exit=124 at 03:05 EDT (15:00 HKT slot, :00/:30-exclusive pattern — same
   signature as 10-13's 7 lost slots). Dramatic improvement 7 → 1 overnight;
   prior night's `hsi.fetch-stagger-2026-10-13` approval was executor-reported
   (needs-agent) and has since expired — whether a human acted is unconfirmed,
   but the symptom collapsed below the ≥3-slots filing bar set 10-12, so per
   §global-4 nothing is re-proposed. Watch: if ≥3 slots lost in a day recurs,
   file a fresh probe/proposal.
2. **Overnight PUT stopped −70 HKD (−34.3%, stop −25%, slippage −9.3pp).**
   Not a system fault — the stop throttle fired, broker confirmed, journal +
   pnl + dashboard agree, book flat. Slippage 9.3pp is the widest this week;
   single-sample, no action (would need a multi-trade slippage sample for a
   proposal).
3. **Adjacent, FM-owned (out of HSI scope):** FM EOD snapshot failed exit=124
   + sleeve engine 6th straight timeout; regulatory-shadow push HTTP 400 7th
   day; MiroFish heartbeat stale 4h. All carried by FM nightly approvals.
   MT4 P1 outage (terminal/EA silent ~9.3h, overall=`down` driver) — MT4 nightly
   owns; does not drive HSI `behavior_status`.
4. **Benign knowns (no action):** ai-team-cron.sh unquoted-expansion quoting
   errors cosmetic (all briefs/decisions emitted); Alpaca SIP-403→yfinance
   fallbacks + one transient 17:00 EDT Alpaca DNS failure (FM scope, recovered);
   pull-social stock-403 bursts are rate-limit noise (pushes succeeded).

## Fix attempts (allowlist only — 0 applied)

- `hsi.executions-check` (safe): **skipped** — approvals + executions queues both
  readable, count 0. Nothing APPROVED-but-unexecuted to run (all of today's
  approved items executor-reported needs-agent; none mechanically safe).
- `hsi.rebuild-state` (safe): **skipped** — no trigger (orphans {}, no stale
  sidecar, journal/state agree).
- `hsi.repush` (safe): **skipped** — no trigger (push-hsi 03:35:09 landed;
  dashboard hsi ok/trusted, open_positions=0 correct).
- `hsi.band-nudge` (risky): **skipped** — trigger absent (distribution 16H/10C
  not degenerate; no backtest evidence).
- Fetch-path fix: **no allowlist entry**; symptom below filing bar → noted only,
  not proposed. Risky-fix count: **0/3** (budget untouched).

## Pending approvals (this run)

None. Tonight's single recovered slot is below the proposal bar, and all prior
HSI approvals are executor-reported/expired with no re-proposal basis.

## Quotes (evidence)

- `[2026-10-14 03:05:02 EDT] [fetch] FAILED (exit=124) — signal run will be skipped`
- `[2026-10-14 03:45:43 EDT] ... [signal] OK / TRADING CRON END ... signal_exit=0`
- `{"direction": "HOLD", "prob": 0.516 ...} ... Hard block: closing auction forming`
- `[2026-10-14 03:30:10 EDT] [pnl] OK / PNL CRON END ... exit=0`
- `Realized: $-70 HKD / Unrealized: +$0 HKD / Net: $-70 HKD`
- `CLOSED ... broker-confirmed close (position gone); P&L -34.3% <= stop -25%`
- `push-hsi.log mtime 2026-10-14 03:35:09 EDT`
- `[2026-10-14 20:30:08 EDT] reported: fm.appr-regshadow-payload-20261014n -> {"ok":true...}`
