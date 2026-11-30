---
date_modified: 2026-10-27
tags: [ai-team, hsi, nightly-brief, behavior-audit]
status: durable
related: ["[[hsi-options]]"]
---

# HSI Nightly Brief — 2026-10-27 (detail)

Nightly heal run at ~20:45 EDT (2026-10-28T00:45Z). Trading date Tuesday 2026-10-27
(HKT Wednesday 2026-10-28 08:45 at run time — past the 16:00 HKT close, full session settled).
Prechecks generated 2026-10-28T00:40Z (quality=`trusted` all 6 sources, health=`ok` all 7,
actions=6 items, approvals readable count=0, executions readable count=0 — no `error`
keys, so no UNKNOWN sources and nothing APPROVED-unexecuted to run). Day settled with
1 explore CALL carried overnight per entry-day exemption; behavior_status=**ok**.

> Path note: the registry-assigned path `2026-10-27-nightly.md` was already
> written by tonight's MT4 nightly agent (its brief JSON points there). Per the
> 2026-10-16 precedent (`-nightly-fm.md` / `-nightly-hsi.md` suffixes, also used
> tonight by the FM nightly), this HSI record lives at
> `2026-10-27-nightly-hsi.md` so neither durable record is destroyed. The brief
> JSON `memory_path` points here.

## 1. Expected vs actual per subsystem (registry §hsi + nightly late-pipeline)

| Check | Expected | Actual | Verdict |
|---|---|---|---|
| Decision runs (~28 in 09:30–16:00 HKT) | ~28 | 28 `kind:decision` rows, 01:01:19Z→07:46:13Z (09:01→15:46 HKT, open through closing-auction block) | PASS |
| Full 9-signal probs + weights per decision | every row | 28/28 carry 11 signals + 10 weights (econ_events superset; exceeds 9-signal floor) | PASS |
| No-trade band [0.47,0.53] respected | every HOLD in-band | 28/28 HOLD, final_prob 0.4943–0.5073, 0 out-of-band; 25 NO_EDGE (s1) + 1 EXPIRY_CONC skip (s5) consistent | PASS |
| Fired-but-unfilled | none | 0 `kind:signal` rows; 2 s5_explore forced CALLs both SUBMITTED with order_ids (8515028, 8515305); first broker-confirmed fill → EOD-flattened; second filled → carried | PASS |
| Positions / book | flat or exempt carry | 1 open overnight: HK.HSI261106C23250000 qty=1 entry=190 (entered 07:16Z post-sweep, held per entry-day exemption); dead zero-qty leg skipped by monitor | PASS |
| push-hsi 03:35 | landed | log mtime 03:35 EDT; tail shows `4026 trades / 3 state / 400 iv / 400 sentiment` | PASS |
| hsi-cron exit | OK | TRADING CRON END 03:46:14 EDT `signal_exit=0`; only expected `time_window_blocked` warning at 15:46 HKT closing auction; `hsi.log` zero ERROR/Traceback lines today | PASS |
| State sidecars | fresh vs journal | intermarket_cache + orphans + 23250000C refreshed 10-27 03:45 EDT (07:45Z monitor); 06-11/08-17 position files are settled/expired legs, journal is source of truth | PASS |
| Dashboard quality/health (hsi) | trusted / ok | quality hsi pass (fired-filled, positions plausible, pnl finite); health ok (17 trades/30d, 1 open) | PASS |
| Infra (registry §infra) | 0 unexpected restarts | trading + algotrade every pod RESTARTS 0; compactors Succeeded | PASS |
| Approval executor | alive, no skip streak | Ran 10:15 + 13:30 + 20:15 EDT today (SPX rollback + 4 FM items consumed as needs-agent); no `dashboard unreachable` skip since 10-23 | PASS |
| Cron harness | briefs/decisions emit | hsi decision rows + hsi main brief 04:36 EDT + FM/MT4 briefs all emitted; ai-team-cron.log chronic `command not found` lines already filed as proposals.md entry by MT4 nightly, NOT duplicated | PASS w/ note (carried proposal) |

## Late-pipeline verification (all Tue ET)

- **fund-manager**: eod snapshot flushed (equity $96,678.31 −$77.04) ✓; regulatory-shadow
  17:35 ran ok ✓ (per fundmanager-cron tail: macro brief sent, no alerts, black-swan scan
  clean); sleeve engine exited 124 non-fatal (FM-owned, in FM nightly scope) ✓;
  push-stocks 19:00 landed (2026-10-27, 200 stocks, 4 quotes) ✓.
- **mt4**: social-signals healthy through 00:15 (0 open, pushes ok; ECON BLACKOUT ±24h
  FOMC suppressing sentiment entries by design; pull-social 403-retry noise = normal
  StockTwits limiting) ✓; EA consumers alive via polls ✓; stuck-pending >24h: none ✓;
  signal-api /healthz ok ✓ (per MT4 nightly).
- **hsi**: push-hsi 03:35 landed ✓; 28/28 HOLD in-band ✓; fired-but-unfilled: none ✓
  (explore CALL #1 EOD-flattened −20 HKD broker-confirmed; CALL #2 carried, unrealized
  −8 HKD at 03:30 pnl run).

## 2. What went wrong today

Nothing in HSI scope. Full-day arc:

1. **Clean HOLD session from s1_control.** All 28 decisions HOLD inside the band
   (0.4943–0.5073, mean ~0.4995 — tight weak-disagreement cluster, futures prob
   sagging into the afternoon: 0.58 → 0.38 as cash gapped −0.86% with HSI futures
   23012 vs prev close 23211). 25 NO_EDGE skips; system correctly sat out.
2. **s5_explore day_lean=CALL fired twice, both filled.** CALL 23300C (06:01Z,
   est 187 HKD, delta 0.39) held intraday (monitor P&L −4.8%→−10.7%), EOD-flattened
   07:15Z, broker-confirmed closed 07:30Z, realized −20 HKD. EXPIRY_CONC guard
   blocked one duplicate-expiry entry (correct). CALL 23250C (07:16Z, est 190 HKD,
   delta 0.40) entered post-sweep, held per entry-day exemption; EOD monitor
   −7.4%, pnl run 1 open / unrealized −8 HKD.
3. **Overnight carry is by design, not a miss.** Entry-day exemption covers the
   07:16Z entry; DTE 10, stop/giveback bands [25%,+50%] intact, sidecar trailing
   state written (peak 182, trail not armed).

## 3. Anomalies vs baseline

- Mean final_prob ~0.4995 is the tightest full-HOLD cluster in recent nights
  (10-26: 0.5000–0.5079) — still in-band, not degeneracy (single day, no
  backtest-backed band change warranted).
- Precheck `exposure-concentration` flags HSI 100% single-contract book — inherent
  to a 1-contract explore book, informational only.
- ECON BLACKOUT ±24h around FOMC 10-28 14:00 ET is suppressing social sentiment
  entries by design (not a pipeline failure).
- Alpaca SIP 403 → yfinance fallback lines in FM logs are steady-state (handled,
  out of HSI scope).

## 4. Fix attempts (allowlist §hsi + §infra + executions re-check)

| id | trigger | risk | action | status |
|---|---|---|---|---|
| hsi.executions-check | nightly re-check of APPROVED-but-unexecuted | safe | Read approvals + executions JSON: both readable, count=0, no `error`; nothing mechanically executable | skipped |
| hsi.rebuild-state | state stale vs journal >1 session | safe | Sidecars fresh (10-27 03:45 EDT); journal-state consistent, orphans empty | skipped |
| hsi.repush | dashboard hsi stale | safe | push-hsi 03:35 landed, dashboard age 12.7h, quality trusted | skipped |
| hsi.band-nudge | degenerate distribution ≥5 sessions | risky | Single full-HOLD day; no backtest support | skipped |
| hsi.threshold-change | weight/band change >0.02 | manual_only | No trigger; nothing proposed | skipped |
| infra.restart-forensics | new restart trading/algotrade | manual_only | 0 restarts all pods both ns, compactors Succeeded | skipped |

Risky budget used: 0/3. No state changed; no rollback needed.

## 5. Pending approvals

None. Queue readable and empty; no rejected item to avoid re-proposing.

## Bottom line

Quiet HOLD session that behaved exactly as designed: 28/28 in-band, control silent,
explore took its two forced shots (one flattened −20 HKD, one carried per exemption),
all pipes green, zero restarts, executor alive, approval queue empty.
Carried (non-HSI) items: SPX human rollback (MT4), cron-script proposal, sleeve
exit-124 (FM) — owned by their respective briefs, not duplicated here.
