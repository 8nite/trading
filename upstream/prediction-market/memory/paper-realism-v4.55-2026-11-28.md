---
title: Paper Realism & Mirroring Parity v4.55
date_modified: 2026-11-28
tags: [paper-realism, execution, mirror, settlement, clob, k8s, deploy]
status: active
related: [paper-realism-v4.54-2026-11-28, mirror-shadow-lane-2026-10-26, live-halt-and-resume-plan-2026-10-25, fixes-2026-09-25-paper-realism]
---

# Paper Realism & Mirroring Parity (`v4.55-paper-realism`)

Follow-up realism, correctness, and mirror-parity release on top of `v4.54-paper-realism-r2`.

## 8 Root Causes & Fixes Shipped

1. **`DOWN` position marking inversion (`engine/execution.py`)**
   - `mark_mid()` now inverts single-sided `down_token` quotes (`100 - px`) consistently with two-sided quotes.
   - Added `mark_side_mid(window_id, side_key)` preferring direct `down_token` mid (falling back to `100 - up_mid`), and switched `unrealized_pnl`, `equity`, `publish_scalars`, and `publish` from `mark_mid()` to `mark_side_mid()`.
2. **Multi-level TAKER BUY VWAP walk in strategy (`engine/strategy.py`)**
   - Added `_default_depth_quote_provider()` (preserving `_default_quote_provider()` touch-only contract for `test_clob_units.py`) and passed `bids`/`asks` through `quotes_for_window()`.
   - `_microbet_candidate()` and `_microbet_leg()` now walk `asks` via `walk_cents_book` across `taker_size_tiers` + `DEFAULT_SIZE_SHARES` up to `min(taker_max_price, floor(fair - edge_threshold))`, using multi-level `worst_px`, VWAP edge, and fillable `planned_size` while keeping touch fallback so thin-book shortfalls still emit `SHADOW` + `REJECT`.
3. **Same-tick `TRIM` match & duplicate prevention (`engine/appwiring.py`, `engine/risk.py`, `engine/execution.py`)**
   - `RiskManager.evaluate()` cancels stale `OPEN` `TRIM` orders on the window before submitting a fresh replacement `TRIM`.
   - `EngineRuntime._tick_once()` runs `broker.match()` after `risk_manager.evaluate()` when unhalted or when risk placed a `TRIM`, removing the 5s match lag.
   - Non-TAKER `_shadow_intent()` (`TRIM`/`HEDGE`) now captures `quote` and `walk` depth when `live_executor` is wired.
4. **CLOB poller cadence vs `ENGINE_BOOK_MAX_AGE_S=2.0` (`engine/config.py`, `polymarket_fetcher/clobclient.py`, `engine/appwiring.py`, `engine/features.py`)**
   - Lowered `CLOB_MIN_INTERVAL_S` and `DEFAULT_MIN_INTERVAL_S` from `2.0s` to `0.9s` (with `5ms` wake-jitter tolerance in `_pace_out()`) and set `_book_poll_loop` interval to `max(0.5, min(1.0, tick_seconds * 2))`, keeping `ENGINE_BOOK_MAX_AGE_S=2.0` intact.
   - Added `_fresh_book()` in `engine/features.py` so stale `received_ts` books do not feed `book_depth_imbalance`, `tape_flow`, or `_prev_books`.
5. **Same-snapshot liquidity double-spend (`engine/execution.py`)**
   - Added `PaperBroker._consumed_depth`, `_effective_quote()`, and `_consume_walk()` keyed by `(token_id, received_ts)` across `submit()` and `match()` (`scaled` by `actual_moved / order.size` on oversell clamps).
6. **Gamma-first settlement & flat `$0` W/L exclusion (`polymarket_fetcher/shortwindow.py`, `engine/settlement.py`, `engine/storage.py`)**
   - Added `ShortWindowSource.resolve_gamma_winner()` and wired `SettlementWorker(gamma_resolver=..., gamma_wait_s=75.0)` in `appwiring.py`. Defers up to `75s` post-expiry awaiting official Gamma `closed=true` resolution before falling back to SpotFeed TWAP.
   - `SETTLE` tape meta now records `had_position` and `settlement_source`, and `EngineRepository.wins_losses_from_settlements()` skips flat zero-share `$0` settlements (`had_position=False`) instead of counting them as losses.
7. **Lock-free live/mirror execution & Gate-5 alignment (`engine/execution.py`, `engine/live_exec.py`, `engine/mirror.py`, `engine/storage.py`, `api.py`, `scripts/mirror_live.py`, `scripts/shadow_recon.py`)**
   - Moved `PaperBroker._post_submit_live()` outside `broker._lock`, skipping non-`TAKER`, downsizing `paper_size >= pilot_cap` to `pilot_cap` (`5`) while preserving `paper_size` and `avg_fill_cents`.
   - Upgraded `engine/mirror.py` to `MIRROR_VERSION = 3`: async bounded queue (`mirror_submit` + `drain_mirror_queue` on `PersistenceWriter` & clean `EngineRuntime.stop()`), open-slot gross cap (`mirror_gross_open_usd`), `(status, ts)` index on `engine_mirror_fills`, bounded `mirror_slot_held` lookback, and `avg_fill_cents`/`paper_size` columns exposed on `/api/engine/mirror/fills`.
   - Fixed `live_exec.py`: `auto_static_gate` requires `side == "BUY"`, deleted duplicate `send()`, ran rate/daily/gross cap checks before `slot_hold()` with an `already_held` guard so failed 2nd/3rd attempts do not free an active slot, and added durable `live_window_taker_count()`.
   - Updated `scripts/mirror_live.py` (downsizes `>= 5` to `5` by default unless `--strict-size`, enforces `LIVE_MAX_GROSS`) and `scripts/shadow_recon.py` (`--pilot-size` default `5.0`, treats `stale=True` as non-fillable).
8. **Dashboard partial-trim truncation & mirror v3 display (`lib/polymarket.ts`, `app/polymarket/page.tsx`, `tests/polymarket-paper-trades.test.ts`)**
   - `buildPaperTrades()` marks truncated windows where `SELL` < `BUY` (and `SETTLE` aged out of `tape-500`) as `UNKNOWN` rather than `CLOSED`.
   - `computeLivePnl()` prefers `avg_fill_cents ?? limit_cents`, and `MirrorRow` surfaces `size/paper_size`, `avg_fill_cents`, and `logic_version` badge.

## Verification & Live Deploy (2026-11-28)

- **Tests**: `compileall` clean; `pytest tests/ -q --timeout=120` → **677 passed, 0 failed**; dashboard `vitest run tests/polymarket-paper-trades.test.ts` → **13 passed**; `npm run build` exit 0.
- **Images**:
  - `registry.nexvision.cc/8nite/prediction-market:v4.55-paper-realism` (`sha256:b930ee862590a6b01081465eb7c29d5c36fdb847a0a03fd3168d06a5c3ea0076`) — applied to `polymarket`, `polymarket-fetch`, `polymarket-shadow-recon` (`--pilot-size 5`), `polymarket-pilot-recon` (`polymarket-shakedown.yaml` updated in git only, NOT applied).
  - `registry.nexvision.cc/8nite/trading-dashboard:paper-realism-20261128` (`sha256:c9e692ac8d09106e6d9eec699795f36fea11fbfef96d087f4b1b72bb291a2ebc`) — applied to `trading-dashboard`.
- **Live checks post-rollout**:
  - `/api/engine/health`: `ok: true`, `running: true`, all 8 threads alive (including `book-poller`), latency `median_ms=75.96`, `p95_ms=649.98` (down from ~4.9s), `persist_mark_ms=0.0`, `last_tick_error=null`.
  - `/api/engine/summary`: `equity=$122,820.15`, `unrealized_pnl=-$27.20`, `gross_exposure_usd=$62.65`.
  - `/api/engine/mirror/status`: `logic_version=3`, `mirror_enabled=true`; `/api/engine/mirror/fills` serves `avg_fill_cents` and `paper_size`.
  - `/api/engine/live/status`: `live_enabled=false`, `auto_pilot=false`, `halt=null`, `total_fills=114`.
  - Read-only `/app/data/polymarket.db` (`mode=ro`): `invariant_err=1.31e-09`, first 53m shows `7/255` fractional multi-level VWAP TAKER BUYs (was `0/867`), `37` downsized `paper_size > size` mirror intents, `SHADOW` `book_age_s ~0.103s`, `28/28` post-grace settlements logged with `had_position` + `settlement_source=spot_twap_fallback` (Gamma closes >75s after expiry).
  - `scripts/shadow_recon.py --db /app/data/polymarket.db --days 1 --pilot-size 5`: exit 0 (`6096` TAKER intents, `99.5%` fillable at 5 shares).
  - `https://trading-dashboard.nexvision.cc/api/health`: HTTP 200 (`polymarket: ok`, `equity: $122,801.94`, `live_fills: 114`).
