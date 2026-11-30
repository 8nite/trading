---
title: Weekly Log Analysis — 2026-06-15 to 2026-06-17 (live PnL review)
date_modified: 2026-06-17
tags: [weekly-analysis, live-pnl, profit-improvement, xauusd, btcusd, lot-sizing]
status: complete
related: [LATEST-SUMMARY, weekly-log-analysis-2026-06-14, deployment-weekly-fixes-2026-06-14, xauusd-signal-ack-gap-2026-06-15, strategy-progress, monthly-3pct-optimization-2026-05-27, dynamic-lot-sizing-2026-06-02]
---

# Weekly Log Analysis — 2026-06-15 to 2026-06-17

Window: Mon 6/15 → Wed 6/17 (3 trading days). This review is **PnL-driven** (queried `GET /api/v1/positions` on the live cluster) rather than log-driven.

## Headline

**Week is green (+$31.34) but masks a serious structural problem: XAUUSD is the single biggest live PnL destroyer, and BTCUSD shorts are bleeding.** The strategy engine and infrastructure are healthy (last week's fixes held). The profit problem is now concentrated in 2 instruments whose **live behavior diverges sharply from backtest**.

## Live PnL — This Week (open_time ≥ 2026-06-15, N=34 closed trades)

| Symbol | N | Net PnL | Wins | WR | Avg/trade |
|---|---|---|---|---|---|
| SPX500 | 2 | **+$43.95** | 2 | 100% | +21.98 |
| WTI | 20 | **+$13.97** | 8 | 40% | +0.70 |
| BTCUSD | 12 | **−$26.58** | 2 | 17% | −2.22 |
| USDINDEX | 0 | — | — | — | — |
| XAUUSD | 0 | — | — | — | — |
| **TOTAL** | **34** | **+$31.34** | 12 | 35% | +0.92 |

Per-day: 6/15 −$4.81 (N=7) → 6/16 +$9.11 (N=12) → 6/17 +$30.18 (N=14). Trend is positive and SPX500's two big longs (+$12.88, +$31.07) drove 6/17.

## Issues by Severity

### P0 — XAUUSD: 0/4 live wins, −$128 lifetime in store (HIGHEST IMPACT)

Memory calls XAUUSD the "highest-conviction live instrument" (1yr PF=2.21, 67% WR, longs-only). **Live reality is the opposite:** every single XAUUSD trade in the store lost, all stopped out within 4–25 minutes.

| Date (UTC) | Lots | Entry | SL | Close | Profit |
|---|---|---|---|---|---|
| 2026-05-18 03:12 | 0.01 | 4534.11 | 4525.5 | 4525.26 | −8.85 |
| 2026-05-18 04:34 | 0.01 | 4539.10 | 4530.8 | 4530.75 | −8.35 |
| 2026-05-22 17:33 | 0.10 | 4523.77 | 4518.18 | 4518.15 | −56.20 |
| 2026-06-08 12:46 | 0.07 | 4336.46 | 4328.88 | 4328.58 | −55.16 |

**Pattern**: `close_price ≈ stop_loss` on every trade. The breakout fires, price immediately retraces to the zone edge (the SL), stops out, then often continues in the signal direction. This is the classic **breakout-SL-too-tight / live-spread-wider-than-backtest** failure mode — the backtest modeled `$2.05 cash_per_contract` commission + `slippage=1`, but live XAUUSD spreads at the breakout instant are wider than the ~6–8pt SL the strategy places.

**Compounding it**: 4 signals were published but only 4 ever made it to a trade (3 more were unacked per [[xauusd-signal-ack-gap-2026-06-15]]). So even signal delivery is partial.

**This is the #1 profit lever.** A 67%-WR backtest delivering 0/4 live wins is a regime/slippage mismatch, not a strategy edge problem. Either (a) the SL geometry needs widening to survive the retracement, (b) retest-entry must be turned on to filter the instant-reversals, or (c) XAUUSD should be paused until recalibrated against 2026 live tick data.

### P1 — BTCUSD shorts: 0/6 wins this week (−$17.51)

BTCUSD is configured `trade_long=true, trade_short=true` (both directions). This week's splits:

| Direction | N | Net PnL | Wins | WR |
|---|---|---|---|---|
| BTCUSD LONG | 6 | −9.07 | 2 | 33% |
| BTCUSD SHORT | 6 | **−17.51** | **0** | **0%** |

All 6 shorts stopped out within 1–14 minutes. `entry=0` on every short in the store (broker fills not backfilled to `open_price`), but the SL distances are tiny (30–450 pts on a $65k asset = 0.05–0.7%). Same failure shape as XAUUSD: breakout fires, immediate retracement, SL hit. Backtest for BTCUSD was **M1 catastrophic, only profitable on H1** — and the H1 edge was long-biased (17.4% monthly). Enabling shorts live adds negative-expectancy noise.

**Last week's W24 BTC was also negative (−$41.55, 1/12 wins).** Two consecutive losing weeks on BTC shorts is signal, not noise.

### P1 — Lot sizing still flat at 0.07 (dynamic lots not yet live)

Every trade this week executed `lots=0.07`. The dynamic-lot code shipped in the API (see [[dynamic-lot-sizing-2026-06-02]]) but **EA v2.08 is still not deployed to the broker terminal** (manual out-of-band step, per [[LATEST-SUMMARY]]). Consequence:

- SPX500's +$43.95 this week would have been ~+$190 at a proper 1%-of-balance size on a $6.5k account.
- WTI is structurally capped at 0.07 because 0.10 × $0.877 SL × 100 = $87.70 > 1% risk. Dynamic sizing fixes this.

This is **free PnL sitting on the table** — the code is done, only the manual EA push is missing.

### P2 — signals.jsonl bloat (operational, not PnL)

Today's monitor: 101,689 lines / 40.2MB (10× the 10K threshold). System debug confirms `bar_retention_bars=5000` is working and 72h log retention is the bulk. Not yet at the 50MB emergency compaction line, but the daily monitor is flagging FAIL every run. Compaction SOP exists at [[signals-jsonl-compaction-procedure-2026-06-15]].

### P3 — Signal droughts (SPX500, USDINDEX, XAUUSD)

- **SPX500**: 5 days silent (last signal 6/12) then 2 winners on 6/17. Session filter `0935-1600 ET` + `MinTP=0.60%` is restrictive but the 2 trades that did fire were both big wins. Probably leave alone.
- **USDINDEX**: 2d silent, ~1 signal/cycle but all `too_old_skipped`. Low-impact (small instrument).
- **XAUUSD**: 6 days silent — but given P0 above, silence is currently *saving money*.

## What's Working Well

- Last week's fixes held: 0 strategy-file warnings, 0 outages, 0 restarts (2d12h uptime), chown self-heal not triggered (no recurrence of the 6/12 ownership outage).
- WTI is the workhorse: 20 trades, +$13.97, 40% WR — consistent with its 36% backtest WR / RR=2.5 profile. Best-calibrated live instrument.
- SPX500 longs hit hard when they fire: 2 trades, +$43.95, both winners.
- Engine skip counters (P2 fix from last week) are exposing `too_old_skipped` / `dup` / `old` correctly — diagnostic gap closed.
- All 5 bars fresh within 1 min, EA polling every 5s, position sync healthy.

## Profit-Improvement Roadmap (re-ranked by $ impact / cost)

| # | Action | Est. weekly $ impact | Cost | Risk |
|---|---|---|---|---|
| 1 | **Push MT4 EA v2.08** (dynamic lots) to broker terminal | +$50–150 (3–5× sizing on winners) | Manual out-of-band | None — code done+tested |
| 2 | **Disable BTCUSD shorts** (`trade_short=false`) | +$17–40/week (stops the bleed) | 1-line pine edit + redeploy | Low — H1 backtest was long-biased anyway |
| 3 | **XAUUSD: widen SL or enable retest entry** (or pause until recalibrated) | +$30–55/trade avoided | 1 param + 1wk backtest | Medium — needs validation |
| 4 | Apply signals.jsonl compaction SOP | 0 (operational) | 30min | Low |
| 5 | Engine-only-on-latest-bar refactor (kill `too_old_skipped` noise) | Indirect | 4–6h + full backtest | Medium |

**Single highest-ROI action is #1** (EA v2.08 push) — it's pure upside, code-complete, just needs the manual broker step. **#2 is the fastest code change** (1 line, same-day deploy, immediately stops the BTC short bleed).

## Pending Decisions (need user input)

1. **XAUUSD**: pause live trading (safest), widen SL geometry, or enable `i_use_retest=true`? 0/4 live wins contradicts a 67% backtest WR — regime/slippage mismatch is the likely root cause.
2. **BTCUSD shorts**: disable now (1-line edit) or wait for a 1-week confirmation backtest?
3. **EA v2.08**: any update on the manual broker-terminal push? Still the biggest free-PnL lever.

## Data Provenance

- PnL table: `curl GET /api/v1/positions` → 240 CLOSED positions, filtered `open_time >= 2026-06-15`.
- Strategy params: live `signal-api/strategy/*.pine` (5 files, no warnings on `GET /api/v1/instruments?scope=live`).
- Pod/image: `signal-api-79fb98584d-wkrds`, image `registry.nexvision.cc/8nite/signal-api:weekly-fixes-20260614`, 2d12h uptime, 0 restarts.
