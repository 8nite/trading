---
title: Unified Paper <-> Mirror <-> Live Parity + Chainlink 60s-TWAP Alignment (v4.56 / v4.57)
date_modified: 2026-11-29
tags: [polymarket, paper-trading, live-trading, mirror, parity, fees, gamma, twap, r1-halt, k8s, deploy]
status: active
related: [INDEX, paper-realism-v4.55-2026-11-28, live-halt-and-resume-plan-2026-10-25, real-money-pilot-checklist-2026-09-30]
---

# Unified Parity & Realism Overhaul (`v4.56-unified-parity` + `v4.57-twap-parity`)

Deployed 2026-11-29 UTC with **`ENGINE_LIVE_TRADING_ENABLED="0"` and `ENGINE_LIVE_AUTO_PILOT="0"`** preserved (wallet `0x34D4F74Ab7cAA5761076b479B1Bdda2B96d4Dd25` untouched at **$187.46 pUSD**, `114` historical live fills frozen).

## 1. What Was Fixed & Unified (`v4.56-unified-parity`)

1. **Exact Polymarket V2 fee curve + zero user gas (`engine/config.py`, `engine/execution.py`)**:
   - `ENGINE_FEE_MODEL=v2_live`: `taker_fee_usd` enforces Polymarket's verified V2 formula `rate * 0.07 * p * (1 - p) * shares` (peak `1.75¢/sh` at `50¢`, verified to 6 decimals against on-chain `OrderFilled` events on 5m/15m BTC/ETH `base_fee=1000` books) and `$0.00` user POL gas (relayer-settled). Replaces Paper's legacy `0.0256` (~`0.5x` understated) curve + `$0.0045/order` gas.
2. **Official Gamma Settlement Bug Fix (`engine/settlement.py`, `engine/appwiring.py`)**:
   - Fixed `rec["window_id"]` lookup bug in `SettlementWorker._resolve_outcome` (`wid = str(window_id or rec.get("id") or rec.get("window_id") or "")`), which had silently caused `28/28` post-`v4.55` settlements to fall back to `spot_twap_fallback`.
   - Raised `ENGINE_GAMMA_SETTLE_WAIT_S` to `300.0`s so Paper/Live settle against official Polymarket Chainlink-resolved outcomes.
3. **Unified Parity Strategy Envelope (`ENGINE_LIVE_PARITY_MODE=1`, `MIRROR_VERSION=4`)**:
   - Unified `engine/live_exec.py`, `engine/mirror.py`, `engine/execution.py`, `engine/storage.py`, `engine/advisor.py`, `api.py`, and `scripts/mirror_live.py`:
     - Sizes `5..15` shares (`ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES=15`), price cap `<=60¢`, `30s` cutoff, `24/7` (`0–24 ET`), `4` concurrent window slots (`ENGINE_LIVE_MAX_OPEN_WINDOWS=4`), `$25/window`, `$100` gross, `$150` daily, `60` daily bets.
     - Forwards filled `TRIM SELL` exits outside `PaperBroker._lock` to Live/Mirror (`FOK`, `no_expiration=True`, inventory-clamped via net `BUY - SELL` held shares; frees slot when remaining shares `< 5`).
     - FOK `BUY` orders sign at the walked book worst price (`exec_price_cents`) instead of the wider strategy limit cap, preventing V2 collateral over-spend.
     - `ENGINE_MIROFISH_ALLOW_LIVE=1` keeps MiroFish advisor active across Paper, Mirror, and Live.
4. **R1 Equity Floor Auto-Halt (`engine/live_exec.py`, `scripts/pilot_recon.py`)**:
   - `ENGINE_LIVE_EQUITY_FLOOR_USD=162.46` (`$187.46 - $25.00`): checks HK-proxied Polygon RPC `pUSD` `balanceOf` + `live_gross_open_usd` (30s cache, fail-closed) before live BUYs and in `pilot_recon.py`; triggers durable `repo.set_halt` + Telegram alert on breach.
5. **R5 SQLite Compaction (`engine/storage.py`, `engine/appwiring.py`)**:
   - Added `(ts)` index on `engine_fills`, `(kind, ts)` index on `engine_tape`, and bounded `prune_historical_telemetry(keep_days=14, batch_limit=50000)` deleting >14d `engine_equity` and non-`SETTLE`/`WARN` `engine_tape` rows without touching financial or settlement audit tables. Removed stale `/app/data/snap.db` (`73 MB`).
6. **Dashboard Parity (`lib/polymarket.ts`, `app/polymarket/page.tsx`)**:
   - `computeLivePnl()` + `fetchLiveSummary()` now handle partial/full `TRIM SELL` cashflows and mirror `v4` / R1 floor display.

## 2. Critical Audit Finding & Chainlink 60s-TWAP Fix (`v4.57-twap-parity`)

- **7-day `--parity` Gamma Replay (Nov 22–29, 2026)**:
  - `537` accepts, `133` `TRIM` exits (`1330` shares), `537/537` Gamma-settled → **`-$106.21` no-kill** (`buys=$1197.36`, `fees=$49.61`, `exits_realized=$287.20`, `remaining_won_shares=315/$315.00`, `remaining_cost=$658.80`).
  - `100` MC draws (`18.3%` FOK-kill): **`mean=$-137.19`**, `sd=$44.69`, `p5=$-224.65`, `p95=$-65.02`, `EV/share=-4.32¢` (lower 95% CI `-7.38¢`).
- **Root Cause Uncovered on 282 Full-Paper Windows**:
  - Scoring unconstrained Paper against official Gamma turned **`+$512.52`** (old Paper settlement + legacy fee) → **`-$247.48`** (Gamma + legacy fee) → **`-$382.77`** (Gamma + V2 fee).
  - Gamma `resolutionSource` on all 4 markets (`btc/eth-updown-5m/15m`) resolves `TWAP_60s(window_end) >= TWAP_60s(window_start)` on `btc-usd-twap-60s-streams` / `eth-usd-twap-60s-streams`.
  - Pre-`v4.57` Paper captured `open_ref` as a single instantaneous Coinbase `first_tick` and computed `spot_distance` from instantaneous spot (with up to `3.0x` late-window logit boost). Across `277` matched settlements, **`15/15` credit disagreements (`0.39–11.43 bps`) resolved 100% against our bot (`$770` Paper credit vs `$0` Gamma)**.
- **`v4.57-twap-parity` Fix (`ENGINE_TWAP_BENCHMARK_MODE=1`, `ENGINE_TWAP_BASIS_DEADZONE_BPS=2.0`)**:
  - `open_reference` (`engine/features.py`) and `resolve_open_reference` (`engine/settlement.py`) anchor `open_ref` to the 60s pre-open TWAP (`open_twap_60s`, falling back to `first_tick` on cold boot).
  - `compute_features_for_window` projects closing TWAP via locked-history weighting (`(locked_span * locked_twap + rem_s * micro_spot_5s) / lookback_s`) during the final `60s` and applies a `2.0 bps` Coinbase-vs-Chainlink basis deadzone.

## 3. Deploy Artifacts & Live Verification

- **`v4.56-unified-parity`**: digest `sha256:2a913c312f9c1373829c7971b01459c704fe0532f29d045bcf5bdc38d9bf41fb`, `684` pytest pass.
- **`trading-dashboard:polymarket-parity-20261129`**: digest `sha256:b64f678a352528d21b4be8eb223a00ec52c2ae1fd8e3238707a5d24bb214da1c`, `23` vitest + `npm run build` pass.
- **`v4.57-twap-parity`**: digest `sha256:f9551e362e142a0d6f05bf7dba2daeb6a83e04f4c13041b4c760329ed77ab64d`, `686` pytest pass; deployed to `polymarket` (`polymarket-7844cd7b5f-v6zjn`, new Gate-1 anchor `2026-11-29T02:51:00Z`, `0` restarts, 8/8 threads alive, `persistence.last_error: null`), `polymarket-fetch`, `polymarket-pilot-recon`, `polymarket-shadow-recon`; `polymarket-shakedown.yaml` updated in git only (NOT applied).
- Observe Paper (now honest V2 fee + official Gamma + Chainlink 60s-TWAP) and Mirror `v4` for **3–7 days** before considering flipping `ENGINE_LIVE_TRADING_ENABLED="1"` + `ENGINE_LIVE_AUTO_PILOT="1"`.
