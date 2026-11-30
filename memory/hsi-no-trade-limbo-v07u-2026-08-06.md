---
title: HSI no-trade limbo — root cause + v07u fix (2026-08-06/07)
date_modified: 2026-08-07
tags: [hsi, bug-fix, decision, no-trade, limbo, thresholds, cap, v07u, journal, timezone]
status: active
related: [INDEX, hsi-decisions-tab-2026-07-24, hsi-positions-fix-2026-07-28, ai-team-followups-2026-08-06]
---

# HSI no-trade limbo (2026-07-09 → 2026-08-06) — root cause + fix

## Symptom
Zero HSI option fills for ~4 weeks (last real trade: PUT `HK.HSI260710P22600000`
submitted 2026-06-30, closed 2026-07-06 CLOSE_STOP −83.7%). Every 15-min signal
run resolved `HOLD`/`NO_EDGE` — the dashboard `hsi-no-trades` limbo detector
fired, and the decisions tab showed final_prob pinned 0.50–0.55.

## Root causes (three stacked gates, all had to be fixed)

1. **`_cap_model` floor crushed bearish model signal** (`src/hsi/decision.py:63`).
   Symmetric cap `cap=0.65 → floor=0.35` compressed ANY raw prob < 0.35 UP toward
   0.35 (`floor + (p-floor)*0.1`). Model was strongly bearish (raw 0.15–0.30)
   since Jul 22 but entered the blend as ~0.33 → PUTs unreachable. **Fix: only
   top side capped; below-floor probs pass through untouched.**
2. **Band too wide for blended probs.** `signal_threshold: 0.55` → call thr 0.55,
   put thr 0.45 (1−thr). Model bearish + TA bullish (0.71–0.84 during the
   Jul 17→Aug 4 rally) cancelled to final ~0.50–0.53 — never crossed either
   edge. **Fix: `signal_threshold: 0.55 → 0.53`** (band [0.47, 0.53]; also
   `decision.call_threshold/put_threshold` in settings.yaml — note run_signal.py
   only reads `strategy.signal_threshold` for these).
3. **Conviction gate blocked weak-but-real fills.** `conviction_gate.min_confidence:
   0.08`; recent conf ~0.04–0.05 (final 0.53 → conf ≈ |Δ0.5|·2·agreement_bonus ≈
   0.05). **Fix: `0.08 → 0.03`** (testing phase: weak fills are evaluable data).
4. **Spread gate blocked the paper chain.** `spread_max_pct: 0.30`; HSI paper
   chain quotes only 4 PUTs, all with spread 0.41–1.52. Closest-to-delta strike
   (P25200000, Δ−0.29, spread 0.41) failed the gate → `NO_LIQUID_OPTION`.
   **Fix: `0.30 → 0.60`.**

Variant bumped `v07t → v07u` (settings.yaml header comment documents the change).

## Verification (2026-08-06)
- Real dry-run with new config: `final=0.458 direction=PUT` (was HOLD at 0.50).
- `build_trade_idea` selected `HK.HSI260814P25200000` (Δ−0.29, spread 0.41 ≤ 0.60),
  sizing budget 38,199 HKD at conf 0.055 → scale 0.2.
- Only remaining block at 04:43 HKT was `TIME_WINDOW` (market closed) — expected.
- First live attempt: next HKT trading window (cron `HSI_LIVE=1` → `--execute`).

## First live fill + E2E sweep (2026-08-07)
The fix fired **the first real paper fill since Jun 30**:
- 09:45 HKT: SUBMITTED PUT `HK.HSI260814P25350000` ×5 @ 190 (ord 8194790)
- 12:00 HKT: CLOSED via stop −25.8% → realized **−245 HKD** (ord 8195217)
- P&L cron OK (`closed:1, realized:-245`), Telegram sent, dashboard health
  now `hsi: ok, ageHours:0, trades_30d:1, open_positions:0`.

E2E sweep (all healthy): 10 cron entries firing on schedule, FutuOpenD up on
11111, hsi_history fresh (last bar = today), models trained Aug 2 (retrain due
Aug 16), journal rows written every 15 min, push → Mongo → dashboard works.

### SECOND BUG found during sweep — journal date bucketing (EDT vs HKT)
The 2026-08-06 journal.py HKT fix (`hkt_today()`) was applied ONLY to
`journal_skip`/`journal_decision`. `execution.py:175` and
`position_monitor.py:433` still used `date.today()` (host EDT), so the SUBMITTED
entry + 8 MONITOR rows for the Aug 7 morning trade landed in
`trades-2026-08-06.jsonl` while the CLOSED row went to 08-07 — splitting one
trade across two day-buckets (broke per-day attribution, latestTradeDate,
daily-loss/idempotency day math).

Fixed — all four files now use `hkt_today()`:
- `src/hsi/execution.py` (journal path + daily-loss/idempotency bucketing)
- `src/hsi/position_monitor.py` (+ `_time_exit_hit` now converts opened_at to
  Asia/Hong_Kong, not host-local, so days_held is correct)
- `src/hsi/pnl.py` (target_date + open-position lookup)
- `scripts/run_signal.py` (staleness check, DTE alignment for expiries/flow)

Data repair: moved the 9 mis-bucketed rows (SUBMITTED + 8 MONITOR) from
`trades-2026-08-06.jsonl` → `trades-2026-08-07.jsonl` (date field fixed),
re-pushed to Mongo. Entry/CLOSING/CLOSED now all under 2026-08-07.

### Other observations (non-blocking)
- `CNH=X yf_empty` warnings in intermarket (yfinance fetch) — pre-existing,
  graceful (signal excluded from blend).
- IV spike warnings (current 21% vs median 19%) — informational, reduces size.
- NFP blackout active Fri 20:30 HKT — `trade_blocked` gates entries (correct).

## Gotchas (do not rediscover)
- `decision.call_threshold/put_threshold` keys in settings.yaml are DEAD for
  run_signal.py — the live band is `strategy.signal_threshold` (+ put = 1−thr).
  Keep both in sync anyway (full_backtest.py reads decision.* directly).
- Journal `signals.model` shows the CAPPED prob, log `prediction.dte_aligned`
  shows RAW — they legitimately differ post-cap.
- The cap floor bug made max-bearish model reads (~0.15–0.30 for 3 weeks)
  effectively invisible; any future "all-HOLD stretch" should check the raw
  model prob vs capped journal value FIRST.
- **ALL journal writers must use `hkt_today()`** — the EDT `date.today()` bug
  was fixed in journal.py first (08-06), then caught leaking into
  execution/position_monitor/pnl/run_signal (08-07). Grep for `date.today()`
  in `src/hsi/` + `scripts/` when touching journal paths.
