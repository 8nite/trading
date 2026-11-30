---
title: MT4 Profitability Overhaul — Strategy, Engine, Sizing & Social Disarm
date_modified: 2026-11-14
tags: [wti, btcusd, false-breakout, social-svc, quarantine, synthetic-bars, h1-aggregation, deployment]
status: deployed-verified
related: [[btcusd-learn-mode-2026-09-30]], [[mt4-quarantine-lane-2026-10-27]], [[deployment-spx500-sizing-2026-10-28]]
---

# MT4 Profitability Overhaul — 2026-11-14

Implemented and deployed all 5 empirical profitability improvements identified from live MT4 performance forensics.

## Changes Shipped (`signal-api` + Strategy ConfigMap + Host)

| Item | Target | Change |
|---|---|---|
| 1a. WTI Major-only + trend bias | `signal-api/strategy/WTI_v2026-10-14-flip-long.pine`, `README.md` | Raised `i_min_signal` `15 -> 150` (Major zones only); enabled native S&R range-midpoint bias (`i_trend_bias = true`, `i_trend_lb = 1500`, `i_trend_margin = 20.0`). |
| 1b. WTI sizing & loss cooldown | `signal-api/k8s/deployment.yaml` | `EA_SYMBOL_RISK_MULT="SPX500:0.5,WTI:0.5"`, `EA_SYMBOL_RISK_CAP_USD="SPX500:40,WTI:40"`, `EA_LOSS_COOLDOWN="SPX500:2h,WTI:3h"`. |
| 2. BTCUSD SHORT-only | `signal-api/strategy/BTCUSD_v2026-09-30-learn.pine`, `README.md` | Disabled `BTCUSD:LONG` (`i_trade_long = false`), kept `BTCUSD:SHORT` (`i_trade_short = true`). |
| 3. False-breakout early exit | `srbreakout/config.go`, `runtime/runtime.go`, `srbreakout/engine.go`, `api/server.go` | Parsed `i_use_fb` & `i_fb_bars` in `runtime.buildConfig`; emitted `ActionClose` (`reason="false_breakout"`) when close re-enters broken zone within `FalseBreakoutBars` without prior SL/TP hit; `server.handleIngestBars` filters orphan engine `CLOSE` signals when no matching `(Symbol, Direction)` position is `OPEN` and skips `MinSignalInterval` cooldown updates for `CLOSE`. |
| 4. Disarm live `social-svc` | Host `crontab` + `api/server.go` | Flipped `SOCIAL_TRADING_DRYRUN=0 -> 1` in host `crontab`; forced `social-svc` `OPEN` signals to `Quarantine = true` in `tagQuarantineLane` and synced `normalized.Quarantine` + `normalized.SuggestedLots` before `CommitPublish` in `handlePublishSignal`. |
| 5. Synth bar hygiene & H1 gap tolerance | `srbreakout/engine.go`, `api/server.go` | Skipped `volume == 0` synthetic flat bars in `GenerateSignals` and `calculateZones` histogram when real-volume bars are present (`hasRealVolume`); widened `aggregateAndUpsertH1` M1 lookback `120 -> 720` and relaxed closed-hour completeness threshold `!= 60 -> < 30`. |

(Companion EA change `v3.16 -> v3.17` in `trading-dashboard/ea/SignalTrader.mq4` adds zero-latency signal execution from `Synth fill` responses and `SyncPositions()` right after `OrderSend`.)

## Verification

- **Go unit tests & vet**: `go test -v ./internal/strategy/... ./internal/api -run 'Test(LoadDir|GenerateSignals|SocialSignal|AggregateH1)' && go test ./... && go vet ./...` — exited `0` (all packages PASS, including new `TestLoadDirParsesCurrentWTIStrategyInputs`, `TestGenerateSignalsFalseBreakoutEmitsCloseSignal`, `TestGenerateSignalsSkipsSyntheticZeroVolumeFlatBars`, `TestSocialSignalForcedToQuarantineLane`, `TestAggregateH1AllowsMinorMinuteGapInClosedHour`).
- **Image & k8s deploy**: `registry.nexvision.cc/8nite/signal-api:mt4-profitability-20261114` (`sha256:d391326a7bf060c6bc96c3ad28379328e651eabaa0a9b01213d79964488a6c85`); replaced `signal-api-strategy` ConfigMap in namespace `algotrade` and applied `k8s/deployment.yaml`; rollout completed `1/1`.
- **Live check**: `curl -sf https://signal-api.nexvision.cc/healthz` -> `HTTP/2 200`, `"status":"ok"`, `strategies.warnings: null`, 5 symbols loaded (`BTCUSD`, `SPX500`, `USDINDEX`, `WTI`, `XAUUSD`), `bars_total: 22271`, `signals_total: 838`, `all_symbols_fresh: true`. Pod logs confirm `BTCUSD` `trade_longs:false, trade_shorts:true` and zero warnings/errors.
- **Crontab check**: `crontab -l` verified `SOCIAL_TRADING_DRYRUN=1` on `scripts/social-signals.py`.

## Rollback

- Image rollback: re-pin `signal-api/k8s/deployment.yaml` image tag to `spx500-sizing-20261028`, revert env vars (`SPX500:0.5`, `SPX500:40`, `SPX500:2h`), and restore strategy ConfigMap from git history (`WTI` `i_min_signal=15`, `i_trend_bias` absent; `BTCUSD` `i_trade_long=true`), then `kubectl replace` ConfigMap + `kubectl apply -f signal-api/k8s/deployment.yaml`.
