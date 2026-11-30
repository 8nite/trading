# HSI Options — Hang Seng Index Call/Put Prediction + Paper Trading

A separate sub-system inside `~/financial-assistance/` for predicting HSI direction
and trading the corresponding HKEX-listed index options on a Futu paper account.

## Architecture

```
┌─────────────────┐    ┌────────────────┐    ┌────────────────┐
│  market_data.py │ -> │  features.py   │ -> │   model.py     │
│ (Futu history   │    │ (RSI/MACD/MA/  │    │ (HistGB 0/1    │
│  + option chain)│    │  vol/regimes)  │    │  P(up @ 3d))   │
└─────────────────┘    └────────────────┘    └────────┬───────┘
                                                       │
                                                       v
┌─────────────────┐    ┌────────────────┐    ┌────────────────┐
│   notify.py     │ <- │ execution.py   │ <- │ strategy.py    │
│  (Telegram)     │    │  (orders +     │    │ (pick expiry,  │
│                 │    │   risk caps)   │    │  strike, size) │
└─────────────────┘    └────────────────┘    └────────────────┘
        ↑                       ↑
        │                       │
        └───────── Futu OpenD (local) ────────> HKEX paper account
```

## Quickstart

### 1. Install dependencies
```bash
cd ~/financial-assistance/hsi
uv sync
cp .env.example .env
# Edit .env: FUTU_TRADE_PWD, TELEGRAM_*
```

### 2. Set up Futu OpenD
- Download OpenD from https://www.futunn.com/download/OpenAPI (Linux x64)
- Extract, run it, log in with your Futu account
- **Switch the OpenD account to "Simulate" (paper)**
- In FutuNiuNiu desktop → Settings → API → create a new key
- Confirm the key in OpenD config

### 3. Verify connection
```bash
cd ~/financial-assistance/hsi
uv run python scripts/test_connection.py
```

Expected: 5/5 checks pass; shows paper account cash, HSI last price, option expiries.

### 4. Pull initial data
```bash
uv run python scripts/fetch_data.py
```
This writes:
- `data/raw/hsi_history.parquet` — 365d of HSI daily OHLCV
- `data/raw/options_chain_<date>.parquet` — current option chain

### 5. (Optional) Train the model
```bash
uv run python scripts/train_model.py
```

### 6. Run a one-shot signal
```bash
uv run python scripts/run_signal.py
```

### 7. Schedule via cron
See `scripts/hsi-cron.sh` — wires the full pipeline (data → predict → execute → journal → telegram).

## Strategy (defaults — see `config/settings.yaml`)

- **Direction model**: HistGradientBoosting on 23 features (returns, volatility, RSI, MACD, Bollinger, MA distances, swing levels, calendar). **Platt-calibrated** — raw proba mapped to empirical base rate via sigmoid fit on val set.
- **Usable horizons**: 3d only (7d/14d/28d rejected by usability gate: AUC < 0.45 or insufficient val data). Model retrained every 14 days.
- **Target**: calibrated P(up @ 3d) > 0.55 → buy call; < 0.45 → buy put
- **Option selection**: expiry **7-14 DTE** (aligned to 3d model horizon), target ~40 delta
- **Sizing**: conviction-scaled (qty ∝ decision.confidence), max 20% of cash base, max 5 contracts, max 3 open positions
- **Risk**: daily loss cap 5,000 HKD. **Time-based exit**: force-close after 4 days (model forecast window expired). Stops are DTE-bucketed:

  | DTE | Stop | Take-profit | Trail activates | Trail |
  |-----|------|-------------|-----------------|-------|
  | ≤ 10 | -25% | +50% | +15% | 12% |
  | ≤ 14 | -30% | +60% | +20% | 15% |
  | ≤ 21 | -35% | +100% | +20% | 18% |
  | ≤ 35 | -40% | +150% | +25% | 20% |

  Plus **DTE-urgency** close (DTE ≤ 4, exit to avoid theta bleed) and **max_hold_days=4** (exit if held past the model's 3-day forecast window, unless in strong profit). Legacy `50% stop / 150% take-profit` kept as fallback only.

## File map

```
hsi/
├── pyproject.toml
├── .env.example
├── config/settings.yaml        # All tunable params
├── src/hsi/
│   ├── client.py               # Futu OpenD wrapper
│   ├── market_data.py          # HSI history + options chain
│   ├── features.py             # Feature engineering
│   ├── model.py                # sklearn HistGB classifier + Platt calibration
│   ├── strategy.py             # Signal → option trade (conviction sizing)
│   ├── execution.py            # Order placement + risk caps
│   ├── journal.py              # structured trade journal (trades-YYYY-MM-DD.jsonl)
│   ├── notify.py               # Telegram
│   ├── logging_setup.py        # structlog
│   └── config.py               # Settings loader
├── scripts/
│   ├── test_connection.py      # Verify OpenD + paper account
│   ├── fetch_data.py           # Pull HSI history + options
│   ├── train_model.py          # (TODO) Fit HSI model
│   ├── run_signal.py           # (TODO) Generate + execute signal
│   └── hsi-cron.sh             # (TODO) Cron entry point
├── data/                       # raw + processed parquet
├── memory/                     # trades, signals, notes
└── logs/                       # rotated logs
```

## Trading hours (HKT)

| Session | Time (HKT) | Notes |
|---|---|---|
| Day | 09:15 – 12:00, 13:00 – 16:30 | HKEX normal hours |
| After-hours | 17:15 – 03:00 | T+1 session |
| Closed | Sat 06:00 – Mon 07:00 | Weekly maintenance |

HSI options expire on the **2nd-last business day** of the contract month. Strike intervals are 200 pts when HSI ≥ 20,000.

## 2026-08-21 additions

- **Forced-scenario harness**: `scripts/forced_scenario.py` + `src/hsi/harness.py` (mock Futu clients) for deterministic pipeline testing without OpenD.
- **sim_replay realism v2** (`scripts/sim_replay.py`): bar-gap stop fills at bar open, seeded slippage; `--seed`, `--sweep`, `--compare` modes with bit-for-bit seed determinism.
- **v07y blend combine variant** (flags default OFF).
- **Exit-quality layer**: min-hold, noise-band, re-entry cooldown, giveback-close arm (flags default OFF).
- **S2/S4 sleeve paper promotion** via `--strategy` routing.
