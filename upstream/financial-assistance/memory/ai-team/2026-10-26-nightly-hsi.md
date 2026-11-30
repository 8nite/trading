---
date_modified: 2026-10-26
tags: [ai-team, hsi, nightly-brief, behavior-audit]
status: durable
related: ["[[hsi-options]]"]
---

# HSI Nightly Brief — 2026-10-26 (detail)

Nightly heal run at ~20:40 EDT (2026-10-27T00:40Z). Trading date Monday 2026-10-26
(HKT Tuesday 2026-10-27 08:40 at run time — past the 16:00 HKT close, full session settled).
Prechecks generated 2026-10-27T00:40Z (quality=trusted all 6 sources, health=ok all 7,
actions=6 items none hsi-owned, approvals readable count=0, executions readable
count=0 — no `error` keys, so no UNKNOWN sources and nothing APPROVED-unexecuted
to run). Day settled clean; behavior_status=**ok**.

> Path note: the registry-assigned path `2026-10-26-nightly.md` was already
> written by tonight's MT4 nightly agent (its brief JSON points there). Per the
> 2026-10-16 precedent (`-nightly-fm.md` / `-nightly-hsi.md` suffixes, also used
> tonight by the FM nightly), this HSI record lives at
> `2026-10-26-nightly-hsi.md` so neither durable record is destroyed. The brief
> JSON `memory_path` points here.

## 1. Expected vs actual per subsystem (registry §hsi + nightly late-pipeline)

| Check | Expected | Actual | Verdict |
|---|---|---|---|
| Decision runs (~28 in 09:30–16:00 HKT) | ~28 | 28 `kind:decision` rows, 01:00:38Z→07:46:02Z (09:00→15:46 HKT, covers open through closing-auction block) | PASS |
| Full 9-signal probs + weights per decision | every row | 28/28 carry 11 signals + 10 weights (incl. econ_events signal; exceeds 9-signal floor) | PASS |
| No-trade band [0.47,0.53] respected | every HOLD in-band | 28/28 HOLD, final_prob 0.5000–0.5079, 0 out-of-band; 26 NO_EDGE + 1 IDEMPOTENCY skips consistent | PASS |
| Fired-but-unfilled | none | 0 `kind:signal` fired rows; sole fired leg was s5_explore forced CALL (SUBMITTED 06:01Z) → broker-confirmed fill → EOD-flattened | PASS |
| Positions / book | flat overnight | 0 open (monitor `0 positions checked`, zero-qty skips on 2 dead legs); day's only trade closed EOD −14 HKD (−9.46%) | PASS |
| push-hsi 03:35 | landed | log mtime 03:35 EDT (15:35 HKT, in-session); latest push 4019 trades / 2 state / 400 iv / 400 sentiment | PASS |
| hsi-cron exit | OK | TRADING CRON END 03:46:03 EDT `signal_exit=0`; monitor crons exit=0 through close (incl. expected `time_window_blocked` warning at 15:46 HKT closing auction) | PASS |
| State sidecars | fresh vs journal | intermarket_cache + orphans refreshed 10-26 03:45; stale 06-11/08-17 position files are settled/expired legs, journal is source of truth | PASS |
| Dashboard quality/health (hsi) | trusted / ok | quality hsi pass (fired-filled, positions plausible, pnl finite); health ok (15 trades/30d, 0 open) | PASS |
| Infra (registry §infra) | 0 unexpected restarts | trading + algotrade every pod RESTARTS 0 (signal-api 1/1 Running 20h); compactors Succeeded | PASS |
| Approval executor | alive, no skip streak | Ran 10:15 + 13:30 + 20:15 EDT today; no `dashboard unreachable` skip since 10-23 | PASS |
| Cron harness | briefs/decisions emit | hsi decision rows + FM/MT4 briefs all emitted; ai-team-cron.log chronic `command not found` lines already filed as proposals.md entry 2026-10-26 by MT4 nightly, NOT duplicated | PASS w/ note (carried proposal) |

## Late-pipeline verification (all Mon–Fri ET)

- **fund-manager**: eod snapshot flushed (equity $96,755.35 +$98.78) ✓; regulatory-shadow
  17:35 ok ✓; fm-research 18:05 ok ✓; push-stocks 19:00 landed (2026-10-26, 200/4) ✓
  (per FM nightly; single `✗ Stocks push failed` line is 10-25 Sunday idle, benign).
- **mt4**: social-signals healthy through 00:15 (0 open, pushes ok) ✓; EA consumers
  alive via polls (stale-timestamp = server artifact) ✓; stuck-pending >24h: none ✓;
  signal-api /healthz ok ✓ (per MT4 nightly).
- **hsi**: push-hsi 03:35 landed ✓; 28/28 HOLD in-band ✓; fired-but-unfilled: none ✓
  (explore CALL filled, EOD-flattened −14 HKD).

## 2. What went wrong today

Nothing in HSI scope. Full-day arc:

1. **Clean HOLD session.** All 28 decisions HOLD inside the band (tightest cluster
   0.5000–0.5079, weak agreement) — no edge all day, system correctly sat out.
   26 NO_EDGE skips + 1 IDEMPOTENCY skip; no anomalies in skip reasons.
2. **Explore leg behaved as designed.** s5_explore forced CALL (prob 0.506 < 0.53
   threshold, day_lean=CALL, target delta 0.4, est cost 148 HKD) filled, then
   EOD-flattened at broker-confirmed close: −14 HKD (−9.46%, bid 134/ask 139).
   Standard explore cost, rationale logged ("overnight gaps killed 4/4 prior
   CALLs — flatten at the bid, re-enter tomorrow").
3. **Old log errors are stale, not live.** `grep ERROR` hits in hsi-cron.log are
   10-19/10-20 `hsi_history_stale` (exit=3); every 10-26 run exits 0. No new failures.
4. **Out-of-scope / steady-state:** precheck actions' 6 items are all MT4/FM-owned
   (SPX500 override critical, execution gap 18, SPX catastrophic-loss, mirofish
   heartbeat, concentration, grandfathered open_price=0) — MT4/FM nightlies own
   them, NOT re-proposed here. Alpaca SIP 403 → yfinance fallback is FM steady-state.

## 3. Anomalies vs baseline

- None vs known baselines: 28 runs (≈28 expected), HOLD share 100% (in-band full
  session is normal for a no-edge day, not degenerate — distribution rule needs
  ≥5 sessions before band-nudge even triggers), final_prob mean ≈0.504 vs band
  midpoint, 0 fills-vs-fired mismatch.
- Rolling context: 15 trades/30d per dashboard health (today: 1 explore round-trip);
  open_positions=0 matches journal.

## 4. Fix attempts (allowlist §hsi + §infra + executions re-check)

| id | trigger | risk | action | status |
|---|---|---|---|---|
| hsi.executions-check | nightly re-check of APPROVED-but-unexecuted | safe | Read approvals + executions JSON: both readable, count=0, no `error`; nothing mechanically executable | skipped |
| hsi.rebuild-state | state stale vs journal >1 session | safe | Sidecars fresh (10-26 03:45); journal↔state consistent, 0 open | skipped |
| hsi.repush | dashboard hsi stale | safe | push-hsi 03:35 landed, dashboard age 12.7h, quality trusted | skipped |
| hsi.band-nudge | degenerate distribution ≥5 sessions | risky | Single 100%-HOLD in-band day is not degeneracy; no backtest support | skipped |
| infra.restart-forensics | new restart trading/algotrade | manual_only | 0 restarts all pods, compactors Succeeded | skipped |

Risky budget used: 0/3. No state changed; no rollback needed.

## 5. Pending approvals

None. No manual_only threshold met (no band/weight change proposed — single-day
100% HOLD is compliant, not degenerate).

## Bottom line

Textbook quiet session: 28/28 in-band HOLDs, one filled explore leg flattened EOD
for −14 HKD, every late pipeline landed (push-hsi, shadow, research, push-stocks,
snapshots), zero drift, zero restarts, empty human queue. Nothing to fix, nothing
to propose.
