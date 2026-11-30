---
title: MT4 Profitability Overhaul — Strategy, Engine, Social Disarm & EA v3.17
date_modified: 2026-11-14
tags: [mt4, profitability, wti, btcusd, false-breakout, social-svc, quarantine-lane, ea-v317, synthetic-bars, h1-aggregation]
status: deployed-verified
related: [k8s-deploy-2026-07-22, spx500-r-gate-and-sizing-2026-10-28, mt4-quarantine-lane-2026-10-27]
---

# MT4 Profitability Overhaul (2026-11-14)

Executed and deployed all 5 improvements across upstream `signal-api` (in `upstream/signal-algo-trade`), host crontab (`social-signals.py`), and `trading-dashboard` (EA `v3.17`).

## Summary of Changes

1. **WTI Major-only + trend bias + SPX500-style risk caps** (`upstream/signal-algo-trade`):
   - `signal-api/strategy/WTI_v2026-10-14-flip-long.pine`: `i_min_signal` `15 -> 150`; added `i_trend_bias = true`, `i_trend_lb = 1500`, `i_trend_margin = 20.0`.
   - `signal-api/k8s/deployment.yaml`: `EA_SYMBOL_RISK_MULT="SPX500:0.5,WTI:0.5"`, `EA_SYMBOL_RISK_CAP_USD="SPX500:40,WTI:40"`, `EA_LOSS_COOLDOWN="SPX500:2h,WTI:3h"`.
2. **BTCUSD SHORT-only**:
   - `signal-api/strategy/BTCUSD_v2026-09-30-learn.pine`: `i_trade_long = false` (kept `i_trade_short = true`).
3. **False-breakout early exit (`i_use_fb`)**:
   - Parsed `i_use_fb` & `i_fb_bars` in `runtime.buildConfig`; `srbreakout/engine.go` emits `ActionClose` (`reason="false_breakout"`) when price closes back inside/across broken zone within `FalseBreakoutBars` before SL/TP.
   - `api/server.go`: `handleIngestBars` drops orphan engine `CLOSE` signals when no matching `(Symbol, Direction)` position is `OPEN`, and exempts `CLOSE` from `MinSignalInterval` cooldown.
4. **Disarm live `social-svc` + enforce quarantine**:
   - Host crontab: flipped `SOCIAL_TRADING_DRYRUN=0` -> `SOCIAL_TRADING_DRYRUN=1` on `scripts/social-signals.py`.
   - `api/server.go`: forced `social-svc` `OPEN` signals to `Quarantine = true` in `tagQuarantineLane` and synced `normalized.Quarantine` + `normalized.SuggestedLots` before `CommitPublish`.
5. **EA v3.17 + Synth bar hygiene + H1 gap tolerance**:
   - `ea/SignalTrader.mq4` (`3.16 -> 3.17`): extracted shared `ExecuteSignalsFromResponse` helper so `UploadLatestClosedBar` `Synth fill` responses execute signals with zero latency alongside `UploadBarRange`; added `SyncPositions()` immediately after `OrderSend` + ack/result in `ExecuteSignal`.
   - `srbreakout/engine.go`: skips `volume == 0` synthetic flat bars when real volume exists (`hasRealVolume`).
   - `api/server.go`: widened `aggregateAndUpsertH1` M1 lookback `120 -> 720` and relaxed closed-hour completeness `!= 60 -> < 30`.

## Deploys & Live Verification

- **`signal-api:mt4-profitability-20261114`** (`sha256:d391326a7bf060c6bc96c3ad28379328e651eabaa0a9b01213d79964488a6c85`) + `signal-api-strategy` ConfigMap replacement: `go test ./... && go vet ./...` exit 0; rollout `1/1`; live `/healthz` `HTTP/2 200` (`strategies.warnings: null`, 5 symbols, `all_symbols_fresh: true`); pod logs confirm `BTCUSD` `trade_longs:false`.
- **`trading-dashboard:mt4-profitability-20261114`** (`sha256:971cb39a22d9c4c146b83a9d1b4071a67d7ae15a19acef7bd6f1510aa5027a73`): `npm run typecheck`, `32/32` vitest (`235/235` tests), `npm run build` green; rollout `1/1`; `/api/health` 200 (`mt4: ok`); `/api/ea?info=1` 200 serving `version:"3.17"` (`sha256:247f6a20d13e066a0245b443c37126d23c10dcdc92118530e56af85010ef3152`, matches local file). Terminal watcher (`ea/Watch-SignalTrader.ps1`) picks up `v3.17` on next poll.
- See upstream details in `upstream/signal-algo-trade/memory/profitability-overhaul-2026-11-14.md`.

See also: [[mt4-quarantine-lane-2026-10-27]], [[spx500-r-gate-and-sizing-2026-10-28]]
