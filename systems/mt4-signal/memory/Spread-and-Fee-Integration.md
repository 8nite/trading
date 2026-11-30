---
title: Spread and Fee Integration Architecture
date_modified: 2026-04-09
tags: [architecture, signal-api, strategy, friction]
aliases: [Spread Integration, Fee Calculation]
---

# Spread and Fee Integration Architecture

For backtesting and live signal generation to remain realistic, our strategy engine must account for broker friction. As established in the [[Algo-Trading-Architecture]] and our [[Strategy-Optimization-Process]], we explicitly model spread constraints.

## 1. MQL4 Spread Extraction
The `SignalBarCollector.mq4` EA captures the dynamic real-time spread via `MarketInfo(sym, MODE_SPREAD)`. It injects this as `"spread"` inside the top-level JSON payload passed to `POST /api/v1/bars/ingest`.

## 2. Go Backend Model
The `Bar` struct inside `signal-api/internal/model/types.go` contains:
```go
Spread float64 `json:"spread,omitempty"`
```
During bar ingestion (`normalizeBars` inside `file_store.go`), incoming bars inherit this spread so it becomes persistently available to the inner strategy logic.

## 3. Strategy Engine Friction
Inside `signal-api/internal/strategy/srbreakout/engine.go`, we derive the monetary value of spread friction for the asset using its `pointSize`:
```go
friction := current.Spread * pointSize
```

### Risk/Reward Adjusted Logic
- **Safety Margin:** Any Take Profit (`TakeProfit`) generated *must* exceed a combined calculation of the raw `minMove` (Target Distance Pct) + the `friction`. This prevents scalping setups where the spread would eat all profits.
- **Risk Multipliers:** Inside `calculateTradeLevels`, `friction` is proactively penalized against the Risk logic (Risk = Distance to SL + Friction) and demanded of the Reward expectation (Reward required = Cost + Friction + Risk * Multiplier).

> [!info]
> Currently, the system models raw "Spread" rather than fixed commissions. Given MT4 provides real-time `MODE_SPREAD`, it handles most variable execution costs automatically. If commissions require inclusion later, they should be mapped via a constant multiplier in the API Configuration mapping (`GET /api/v1/config`).
