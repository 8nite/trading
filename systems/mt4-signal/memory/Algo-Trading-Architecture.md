---
title: Algo Trading Architecture
date_modified: 2026-04-09
tags:
  - architecture
  - mt4
  - signal-api
aliases:
  - System Architecture
---

# Algo Trading Architecture

This project implements a system for S&R (Support & Resistance) Breakout trading.

> [!info] Core Philosophy
> The strategy relies on pure price action using consolidation breakouts without conventional technical indicators (No MACD, RSI, SMA).

## System Components

1. **MT4 Publisher EA**: Uploads closed `M1` bars to the `signal-api` (`POST /api/v1/bars/ingest`). It does not run strategy calculation locally.
2. **Signal System (`signal-api`)**: Serves as the strategy engine. Stores bars, scans `signal-api/strategy/` for the per-symbol Pine file, maps the Pine logic into its own backend engine, and outputs generated signals to a store.
3. **MT4 Executor EA**: Polls `signal-api` (`GET /api/v1/signals/poll`), processes generated signals, places the trade in MT4, and acknowledges it (`POST /api/v1/signals/ack`).

## Configuration Management

Configuration is handled dynamically via the backend to prevent hardcoded settings in the MT4 EAs.
- EAs do not rely on `extern` variables for tuning.
- EAs fetch runtime parameters upon initialization and periodically using `GET /api/v1/config`.
- [[SignalExecutor-Workflow]] includes synchronization of real-time trade position back to the API.

See the [[Strategy-Optimization-Process]] for details on tuning constraints.
