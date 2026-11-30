# hot-garbage // POLYMARKET BOT V4.2

A **paper-trading terminal** for Polymarket's short-window crypto markets
(BTC/ETH up-down contracts on 5-minute and 15-minute windows). The engine
ingests **real market data** — Gamma event metadata, CLOB order books, and
live BTC/USD + ETH/USD spot tickers — and paper-executes a hybrid strategy
against a simulated wallet: every fill, fee, and PnL number is **simulated**
against those real prices.

> ⚠️ **No real money.** There are no API keys, no wallet, and no real orders,
> ever. All trading is simulated in-process (paper broker). Nothing here is
> financial advice; the "bot" cannot place trades on any venue.

## Architecture Map

```
[Gamma API]        [CLOB API]         [Coinbase / Binance spot]
     |                  |                       |
     +------------------+-----------------------+
                        v
   polymarket_fetcher/   (poller threads wrapped in resilience.py:
                        retry/backoff, rate limiting, circuit breaker;
                        shortwindow.py discovers 5m/15m binary windows,
                        clobclient.py parses books -> integer cents,
                        spotfeed.py tracks rolling tick history)
                        |
                        v
   engine/               (pure Python, no Flask; lock-guarded snapshots)
     features.py       -> 7 live feature vectors per window
     model.py          -> Fair P(Up) logistic blend (+confidence)
     strategy.py       -> maker quotes, directional micro-bets,
                          complete-set arbs, dynamic hedges
     execution.py      -> PaperBroker: simulated matching, fees,
                          matched-set vs residual inventory
     risk.py           -> exposure caps, drawdown index, CUT RISK trims
     settlement.py     -> resolves expired windows via spot TWAP
     tape.py           -> append-only FILL/QUOTE/SETTLE/CUT event log
     storage.py        -> SQLite persistence + restart recovery
                        |                                |
                        v                                v
   api.py               REST /api/*      Socket.IO namespace /terminal
   (Flask, port 5002)   (state_tick @1 Hz + fill/tape/lifecycle events)
                        |
                        v
   templates/terminal.html + static/js/terminal/*.js
   vanilla JS + Canvas/SVG terminal UI (no frameworks, no page reloads)
```

Routes: `/` serves the V4.2 terminal; `/classic` keeps the original fetcher
dashboard (legacy routes and APIs unchanged).

## Quickstart

Requires Python 3.12. From the repository root:

```bash
# 1. Virtual environment
python3 -m venv venv
venv/bin/pip install flask requests flask-socketio pytest pytest-timeout python-socketio

# 2. Run the app (debug hooks + verbose engine logging enabled)
ENGINE_DEBUG=1 venv/bin/python api.py

# 3. Open the terminal
#    Terminal UI : http://localhost:5002/
#    Classic UI  : http://localhost:5002/classic
```

The app binds **port 5002** only. `ENGINE_DEBUG=1` additionally mounts the
sanctioned debug endpoints under `/api/engine/debug/*` (see below); boot
without it for a clean run.

## Tests

```bash
venv/bin/python -m pytest tests/ -q --timeout=120
```

The full suite covers model math, arb detection, broker matching/fees, risk
caps, settlement winner logic, storage restart recovery, REST endpoint shapes,
and UI-facing snapshot contracts. A quick byte-compile check of all packages:

```bash
venv/bin/python -m compileall -q api.py main.py engine polymarket_fetcher tests
```

## Configuration (ENGINE_* env vars)

All tunables are read **once at boot** from `engine/config.py` (see that
module's docstring for the full table). Key knobs:

| Env var | Default | Purpose |
|---|---|---|
| `ENGINE_PAPER_DEPOSIT_USD` | `8600` | Starting paper bankroll deposit |
| `ENGINE_TICK_MS` | `1000` | Strategy-loop base cadence |
| `ENGINE_EDGE_THRESHOLD_CENTS` | `10` | Min executable edge (fair − ask) before directional taker bets fire |
| `ENGINE_RISK_DRAWDOWN_TRIGGER` | `0.8` | Drawdown index (0–10) that forces CUT RISK trims |
| `ENGINE_MAX_GROSS_USD` | `50000` | Gross exposure cap |
| `ENGINE_MAX_RESIDUAL_PCT` | `0.39` | Per-window residual (directional) share cap |
| `ENGINE_FEE_RATE` | `1.0` | Taker fee scale (1.0 = live 2026 curve, ~1.56% peak at 50¢; aggressive TAKER/TRIM/MINT/HEDGE fills pay, passive MAKER fills free) |
| `ENGINE_ENABLE_MAKER` | `0` | Maker quoting paused until the skew/cancel rebuild proves itself |
| `ENGINE_MAX_TAKER_PER_WINDOW` | `8` | Max taker micro-bets per window (stop chasing) |
| `ENGINE_TAKER_CUTOFF_S` | `30` | No new taker positions this close to expiry |
| `ENGINE_BOOK_MAX_AGE_S` | `2` | Reject paper execution when the local CLOB book receipt is older |
| `ENGINE_REQUOTE_CENTS` | `2` | Fair-value move that triggers maker requotes |
| `ENGINE_MAX_ORDER_RATE_PER_TICK` | `10` | Submissions allowed per tick per window (REJECT beyond) |
| `ENGINE_MAX_SINGLE_ORDER_SHARES` | `500` | Hard size ceiling per order (REJECT beyond) |
| `ENGINE_DB_PATH` | `polymarket.db` | SQLite file (point at a temp DB for empty-state runs) |
| `ENGINE_MIROFISH_MODE` | `off` | Paper advisor mode: `off`, `shadow`, or `apply` |
| `ENGINE_MIROFISH_MAX_AGE_S` | `16200` | Maximum forecast age (4.5h) |
| `ENGINE_MIROFISH_MAX_DELTA_CENTS` | `3.0` | Hard P(Up) blend bound (±3¢) |
| `ENGINE_MIROFISH_MIN_CONFIDENCE` | `0.2` | Minimum per-asset forecast confidence (blend also scales by confidence) |

Paper TAKER execution walks every displayed CLOB level within the submitted
limit, requires full cumulative depth (FOK), fills at level-weighted VWAP, and
charges the taker fee per consumed level. Books older than
`ENGINE_BOOK_MAX_AGE_S` cannot trade. Valid TAKER intents are written to the
SHADOW tape before execution, so paper rejects remain visible to the
live-realism audit.

Two further env vars exist as **internal performance tunables**, readable at
boot but deliberately outside the sanctioned set-config surface:
`ENGINE_CLOB_MIN_INTERVAL_S` (default `2.0`, minimum spacing between outbound
CLOB batch-book calls) and `ENGINE_WAL_CHECKPOINT_BYTES` (default `128 MiB`,
soft WAL size threshold that triggers an idle checkpoint). See
`engine/config.py`.

Bare aliases apply where config *keys* are accepted: the sanctioned
set-config debug hook (`{"key": "EDGE_THRESHOLD_CENTS", ...}` ≡
`ENGINE_EDGE_THRESHOLD_CENTS`) and engine-config attribute access in code.
In the process environment only the deposit has a bare spelling —
`PAPER_DEPOSIT_USD` (legacy alias of `ENGINE_PAPER_DEPOSIT_USD`; `DEPOSIT_USD`
is accepted as a set-config key only) — every other knob must use its full
`ENGINE_*` env name.

## MiroFish paper advisor

`engine/advisor.py` consumes immutable `polymarket-mirofish/v1` BTC/ETH 4h
forecasts. It is **PAPER directional micro-bets only**: maker quotes,
complete-set arbs, risk trims/fairs, and the live executor never read it.
Invalid, stale, expired, low-confidence, or future-dated artifacts fail to
the unchanged baseline. The blend is
`baseline + clamp(confidence × (forecast − baseline), ±max_delta_cents/100)`.
If either `ENGINE_LIVE_TRADING_ENABLED` or
`ENGINE_LIVE_AUTO_PILOT` is truthy, the effective mode is forced to `off`.

- `off`: baseline only.
- `shadow`: submit baseline; record the bounded counterfactual on the INFO tape.
- `apply`: submit the adjusted decision; may add, suppress, flip, or downsize,
  but never upsize or go below the 5-share floor. Every existing micro-bet gate
  still applies.

The public `GET /api/engine/advisor/seed` returns only current BTC/ETH spots,
ACTIVE/EXPIRING 5m/15m windows, model values, and quotes. The host producer
`scripts/mirofish_polymarket.py` is stdlib-only, disabled unless
`PM_MIROFISH_ENABLED=1`, dry-run by default, and persists before authenticated
POST to `/api/engine/advisor/artifact`. It prepares one combined BTC+ETH run
(`parallel_profile_count=3`), starts it through the sidecar API with
`max_rounds=1` and `wait_for_commands=false`, and retains failed POSTs for
retry. Set `PM_MIROFISH_DRYRUN=0` and `ENGINE_MIROFISH_INGEST_TOKEN`; the token
is deliberately excluded from runtime set-config. `GET
/api/engine/advisor/status` exposes only sanitized mode, counters, and latest
metadata. Artifacts survive restart in the additive `engine_advisor_artifacts`
table; no advisor DB/network I/O occurs in the strategy tick.

## Debug Hooks (sanctioned surfaces)

Mounted only when booted with `ENGINE_DEBUG=1`; they exist so validators can
prove degradation/recovery behavior without ad-hoc hacks:

- `POST /api/engine/debug/kill-poller {"target": "spot"|"gamma"|"clob"}`
- `POST /api/engine/debug/revive-poller {"target": ...}`
- `POST /api/engine/debug/set-config {"key": "...", "value": ...}` — runtime
  override of any documented tunable (restore afterwards).

There is deliberately **no** reset endpoint: restart-recovery from the
database is part of the contract (`kill -9` the app; positions, orders, cash,
and deposits come back intact on reboot).

## Known Limitations

- **Rollover-instant ribbon transient**: at the exact 5-minute rollover,
  settle-cancels can land between a broadcaster snapshot and a same-instant
  REST read, so ±1-tick tolerance may be exceeded transiently. Inherent to any
  two-source read; it self-corrects on the next tick.
- **5-share residual-cap CUT repetition**: the minimum lot is 5 shares, so a
  one-sided 5-share position pins the residual ratio at 100%, which stays above
  the 39% residual cap — risk CUT events can therefore repeat indefinitely
  instead of converging. Strategy-config physics, cosmetic.
- **Large `/api/engine/state` payload**: the state snapshot carries all
  historical (mostly SETTLED) windows; the UI filters correctly, but raw
  responses grow over time.
- External feeds (Gamma/CLOB/Coinbase/Binance) can rate-limit or hiccup; the
  engine degrades gracefully with stale-data badges and INFO tape events
  rather than crashing.
