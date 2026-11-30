---
title: Weekly Log Analysis — 2026-06-22 to 2026-06-27 (Thu/Fri focus)
date_modified: 2026-06-27
tags: [weekly-analysis, profitability, btcusd, usdindex, wti, signal-ack-gap, tp-missing-bug, commission-sync]
related: [btcusd-config-regression-fix-2026-06-25, LATEST-SUMMARY, daily-monitor-2026-06-26]
---

# Weekly Log Analysis — 2026-06-27

## Headline

Week PnL: **−$26.46** over 59 trades (37% WR). BTCUSD bled (−$44.66), WTI earned (+$16.11).

## Real PnL by Symbol (positions, not signal_history)

| Symbol | N | W | L | WR | Net |
|---|---|---|---|---|---|
| BTCUSD | 33 | 11 | 22 | 33% | **−$44.66** |
| WTI | 19 | 9 | 10 | 47% | **+$16.11** |
| SPX500 | 6 | 2 | 4 | 33% | +$2.63 |
| USDINDEX | 1 | 0 | 1 | 0% | −$0.54 |

## Thursday 2026-06-25: −$18.82 (14 trades, 29% WR)

- **8 of 9 BTC trades ran on the REJECTED m1-relaxed config** (pre-fix, before 14:52Z when [[btcusd-config-regression-fix-2026-06-25]] landed).
- BTC pre-fix bleed = −$21.20 (8 trades)
- BTC post-fix: 1 trade, +$1.46 (sample too small)
- WTI 0/2 = −$1.75 (tight SL hits)
- SPX500 1W/2L = +$2.67 (one +$17.51 winner carried it)

## Friday 2026-06-26: +$0.04 (4 trades, 25% WR)

- WTI 1W/2L = +$0.58 (one +$3.67 winner)
- USDINDEX TP=None bug: SHORT @101.39, TP=0, closed in 4 sec, −$0.54

## Issues Found

### 1. Friday monitor "0/50 ACKed" was MISLEADING

[[daily-monitor-2026-06-26]] claimed EA never ACKed — but **59 trades DID execute**. Positions exist with signal_id linkage and matching open_times (e.g. signal 6/26T07:14:01 → position 6/26T07:14:07, 6 sec later). The signal_history endpoint shows EXPIRED because the EA doesn't call `POST /signals/ack` after order placement — an **observability bug, not a trading bug**. Real signal consumption is fine.

### 2. USDINDEX running rejected config + TP=None bug

- File: `USDINDEX_v2026-06-08-m1-relaxed.pine` (REJECTED — see [[btcusd-config-regression-fix-2026-06-25]] §"Same Problem Affects SPX500 and USDINDEX")
- Strategy's own author notes: full-year PF=0.46, "Not recommended for routine use"
- **8 of 100 recent USDINDEX signals have `take_profit=None`** → broker treats as immediate close → instant losses
- TP=None occurs when no qualifying consolidation zone exists in breakout direction (fallback path)

### 3. Commission sync bug — ALL trades show commission=0

Every position record has `commission=0` across all symbols ever traded. Pine files declare $10 cash_per_contract (BTC) and 0.04% percent (USDINDEX). Either broker isn't charging, or EA isn't syncing commission field. **If broker IS charging, real PnL is materially worse than reported.** Needs verification.

### 4. Monitoring cron STILL broken (Thu + Fri both failed)

`logs/codex-system-debug/20260625-010001/final-message.txt` and `20260626-010001/final-message.txt` both show `UnknownError` from `opencode/deepseek-v4-flash-free`. Same issue flagged in [[LATEST-SUMMARY]] on 6/25 — still not fixed. Daily monitor (09:00Z) ran successfully on 6/26 (124KB log), but system-debug (01:00Z) is dead.

### 5. signals.jsonl bloat — 71.4 MB / 180,184 lines

Compaction cron ran successfully on 6/21 but bloat has rebuilt. Action: re-run compaction.

## Profitability Levers (priority order)

1. **Verify broker commission** — if actually charged, recompute true PnL. May flip WTI from +$16 to negative.
2. **Disable USDINDEX** or restore pre-6/23 H1 config (rejected config + TP=None bug = guaranteed losses)
3. **Watch BTC post-fix** — only 1 trade since fix, can't conclude yet. If next week still bleeds, strategy needs review.
4. **Fix monitoring cron** — swap `deepseek-v4-flash-free` model.
5. **Run signals.jsonl compaction** (71 MB).
6. **Push EA v2.08** (dynamic lots) — already known lever from [[LATEST-SUMMARY]].

## Do NOT do

- Do not disable BTC shorts again — backtest confirms shorts are the stronger side (PF=1.45). The 6/23 disable was based on N=6 live noise.
- Do not trust the signal_history `status=EXPIRED` field as evidence of non-execution. Cross-check with positions endpoint.
