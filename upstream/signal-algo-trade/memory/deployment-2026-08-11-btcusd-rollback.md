---
title: "Deployment 2026-08-11 — BTCUSD strong-zones rolled back to v2026-05-28-h1"
date_modified: 2026-08-11
tags: [deployment, btcusd, rollback, strong-zones, configmap, h1-m1-poll-mismatch, only-wti-trading]
status: active
related:
  - "[[deployment-2026-08-02-btc-strong-zones]]"
  - "[[LATEST-SUMMARY]]"
  - "[[daily-monitor-2026-08-11]]"
  - "[[TODO-followups]]"
---

# Deployment 2026-08-11 — BTCUSD rollback (strong-zones → v2026-05-28-h1)

**Trigger:** User report "MT4 signal still trading WTI only." Diagnosis: BTCUSD
strong-zones produced **0 signals in 9 days** since the 08-02 deploy (08-05 hand-edit
to `i_min_signal=50` did not help — live zones never cross strength 50). The
TODO-followups B1 "cadence drops below operational" rollback condition was met.

## What shipped

ConfigMap `signal-api-strategy` (ns `algotrade`): key `BTCUSD_v2026-08-02-strong-zones.pine`
REPLACED by `BTCUSD_v2026-05-28-h1.pine`. Pod rolled: `signal-api-5d46459bf5-9npjh`
(started 2026-08-11T14:19Z).

### Param deltas (live before → live after)

| Param | strong-zones (08-02 deploy) | 08-05 hand-edit | **Rolled back (this deploy)** |
|---|---|---|---|
| `i_min_signal` | 80 | 50 | **15** |
| `i_min_tp_pct` | 0.70 | 0.40 | **0.70** (restored) |

Only those 2 inputs changed vs the immediately-prior live file; all other params,
the zone-detection loop, and the H1 structure are byte-identical between the two
releases (md5 differs only on the 2 input lines + 2 doc lines).

## Files

- `signal-api/strategy/BTCUSD_v2026-05-28-h1.pine` (live; copied verbatim from
  `releases/pine/BTCUSD/v2026-05-28-h1/tradingview-script.pine`, md5 `0590ce0...`)
- `signal-api/strategy/BTCUSD_v2026-08-02-strong-zones.pine` — **removed** (engine
  picks the alphabetically LAST file per symbol, so both files cannot coexist).
- ConfigMap backup: `/tmp/opencode/cm-signal-api-strategy-BACKUP-20260811T142005Z.yaml`
- `releases/pine/BTCUSD/v2026-08-02-strong-zones/` retained as research archive
  (validated on backtest but never validated live — 9 days, 0 signals).

## Deploy method (used the documented safe procedure)

```
# 1. Backup
kubectl get cm signal-api-strategy -n algotrade -o yaml > /tmp/opencode/cm-...-BACKUP-<TS>.yaml
# 2. Swap file in canonical dir
cd signal-api/strategy && rm BTCUSD_v2026-08-02-strong-zones.pine
cp .../releases/pine/BTCUSD/v2026-05-28-h1/tradingview-script.pine BTCUSD_v2026-05-28-h1.pine
# 3. Rebuild + replace (NOT apply — see [[deployment-2026-08-02-btc-strong-zones]] gotcha)
kubectl create cm signal-api-strategy -n algotrade --from-file=. --dry-run=client -o yaml \
  | kubectl replace -f -
# 4. Roll pod (checksum annotation TODO C1 still not deployed)
kubectl rollout restart deploy/signal-api -n algotrade
```

## Verification (14:21Z, ~2min post-roll)

- Pod 1/1 Running, 0 restarts.
- `/healthz` → strategies.symbols = `[BTCUSD, SPX500, USDINDEX, WTI, XAUUSD]`, **warnings=null**
  (confirms single BTCUSD file detected, no duplicate-symbol warning).
- All 5 symbols bars fresh (14:19Z).
- Engine scan at 14:21:01Z: BTCUSD zones=20, breakouts_detected=18, signals_generated=0
  (expected — pod only 2min old, next H1 bar close at 15:00Z is the first opportunity).

## ⚠ CRITICAL — H1/M1 poll mismatch is the OTHER half of this fix

**The rollback unblocks signal GENERATION. It does NOT unblock CONSUMPTION.**

Live executor poll (every ~5s, all 5 symbols):
```
GET /api/v1/signals/poll?symbol=BTCUSD&timeframe=M1&...
GET /api/v1/signals/poll?symbol=USDINDEX&timeframe=M1&...
```

But BTCUSD + USDINDEX strategies run on **H1**. Server-side filter at
`signal-api/internal/store/file_store.go:623`:
```go
if filters.Timeframe != "" && !strings.EqualFold(signal.Timeframe, filters.Timeframe) {
    // signal filtered out
}
```

→ Every H1 signal is invisible to an M1 poll. BTCUSD/USDINDEX will generate signals
that the executor can never consume.

**Fix required (user action — broker terminal push):** the SignalExecutor EA
(`releases/mt4/executor-ea/`) must poll with the strategy's actual timeframe per
symbol (H1 for BTCUSD+USDINDEX, M1 for WTI+XAUUSD+SPX500), OR poll without the
timeframe filter, OR poll both. Server-side cannot fix this without an image rebuild
(option: auto-fallback to strategy-timeframe when poll-timeframe yields nothing —
deferred, not in scope today).

This same bug caps USDINDEX consumption (separate from USDINDEX's own dormant-regime
issue, DX ranging 97-103).

## Watch items (post-rollback)

1. **First BTCUSD H1 signal generation** — should occur within 1-3 days at the
   historical cadence (192 trades/yr ≈ 3-4/week at i_min_signal=15). Check
   `signals_generated > 0` in scan summary after the next H1 breakout.
2. **Consumption still blocked** until EA poll fix is pushed — a generated-but-unconsumed
   BTCUSD signal will show as EXPIRED in the history (same signature as the 08-06
   XAUUSD ack-gap, but root cause is the poll filter, not EA offline).
3. **Do NOT re-promote strong-zones** without live evidence the PF improvement
   materializes. Backtest PF 1.13→1.23 was never validated live (0 signals in 9 days
   at either i_min_signal=80 or =50). The formation-property structural theorem may
   still hold, but the threshold needs recalibration to actual live zone-strength
   distribution before re-promotion.

## Honest accounting

- BTCUSD trading frequency is NOT fully restored by this deploy alone. It is a
  necessary (generation unblocked) but not sufficient (consumption still capped)
  step. The sufficient fix requires the broker-side EA push.
- XAUUSD silence investigated in parallel — NOT a config bug, see
  [[daily-monitor-2026-08-11]] "XAUUSD silence" section. No action taken.
