---
title: Deployment 2026-06-23 — XAU zone fix + BTC short disable
date_modified: 2026-06-23
tags: [deployment, xauusd, btcusd, configmap, strategy-fix]
status: deployed-verified
related:
  - "[[xau-zone-geometry-fix-2026-06-19]]"
  - "[[backtest-direction-findings-2026-06-18]]"
  - "[[LATEST-SUMMARY]]"
  - "[[deployment-weekly-fixes-2026-06-14]]"
---

# Deployment 2026-06-23 — XAU zone fix + BTC short disable

## What changed

Two strategy edits deployed together via configmap update + rollout restart.

### 1. XAUUSD — zone geometry fix deployed (from 6/19 diagnosis)

| Param | Old | New | Rationale |
|---|---|---|---|
| `i_merge` | 0 | 2 | Widen zones (was $2-wide at $4500+ gold) |
| `i_max_zone_w` | 7 | 15 | Allow fusing buckets into $4-5 zones |
| `i_min_sl` | 12 | 2000 | $0.12 → $20 cushion (inverted-U sweet spot) |

Backtest validated 2026-06-19: full-year PF 0.06→0.65, no regression on 2025 shock (PF 3.90).
See [[xau-zone-geometry-fix-2026-06-19]] for full diagnosis.

### 2. BTCUSD — shorts disabled

`i_trade_short = input.bool(true, ...)` → `input.bool(false, ...)`

BTC shorts lost consistently:
- W24 (6/15-17): 0/6, −$17.51
- W25 (6/19-23): 1/10, −$19.12
- Cumulative live: 2/16, −$36.63

Backtest showed shorts PF ≥ longs in some quarters but live evidence is overwhelming. Reversible 1-line edit.

### 3. Repo sync

Repo was missing 3 cluster-canonical files (BTC/SPX500/USDINDEX v2026-06-08 variants). Synced:
- `signal-api/strategy/BTCUSD_v2026-06-08-m1-relaxed.pine` (with trade_short=false)
- `signal-api/strategy/SPX500_v2026-06-08-m1-session-fix.pine`
- `signal-api/strategy/USDINDEX_v2026-06-08-m1-relaxed.pine`
- XAU match confirmed between repo and cluster

Removed stale pre-6/8 files: `BTCUSD_v2026-05-28-h1.pine`, `SPX500_v2026-05-11-shorts-only.pine`, `USDINDEX_v2026-05-28-h1.pine`.

## Deploy steps executed

1. Pulled all 5 files from cluster `configmap/signal-api-strategy`
2. Applied 3 XAU param edits + 1 BTC bool flip
3. Updated configmap: `kubectl apply -f -` (configmap/signal-api-strategy configured)
4. Rollout restart: `kubectl rollout restart deployment/signal-api`
5. Verified: pod healthy, all bars fresh, SPX500 SHORT trade placed within 6s

## Post-deploy verification

```
signal-api-698d8d54c6-5fc5n  Running  0 restarts
Collector: healthy, all 5 bars at 73s
Executor: healthy, placed SPX500 SHORT ticket=248390414
Strategies: 5/5 loaded, 0 warnings
Signals: 326 total, 1 active (engine rescanned on restart)
```

## Still pending

- **MT4 EA v2.08 (dynamic lots)** — flat lots=0.07 still active
- **Daily monitor / codex-debug cron** — both dead since 6/19 due to `opencode/deepseek-v4-flash-free` provider outage
