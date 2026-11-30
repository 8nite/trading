---
date_modified: 2026-06-06
tags: [hsi, time-window, hkex, options, gating, decision-engine]
[[wikilinks]]: [[hsi-multi-signal-decision-2026-06-06]], [[hsi-build-session-2026-06-06]]
---

# HSI Time-of-Day Trading Window Gate (2026-06-06)

## Decision
Added hard time-of-day gate to `scripts/run_signal.py`. Refuses to execute trades outside the two known-good HKT windows unless `--force` is passed.

## Why
- HSI options open 9:15am HKT but HSI underlying opens 9:30am. The 9:15-9:35 window has no underlying reference; spreads widen.
- Academic research: HSI is significantly more volatile than HSIF for first 15-30min after market open (noise trading, not information).
- Lunch 12:00-13:00: market closed.
- 15:30-16:00: closing auction forming, wild moves.
- Expiring contract closes 16:00 (not 16:30) on expiry day.
- AHT 17:15-03:00: different liquidity regime, US-driven — wrong tool for our signal-driven approach.

## Implementation
1. **`src/hsi/time_window.py` (new)** — pure functions:
   - `evaluate_trading_window(cfg, now)` → `TimeWindowDecision(allowed, reason, current_hkt, weekday, in_window, in_block, next_window)`
   - `evaluate_expiry_safety(cfg, dte, expiry_date, is_friday, is_afternoon, now)` → `(ok: bool, reason: str)`
   - 22-case self-test, all PASS
2. **`config/settings.yaml`** — new `strategy.trading_window` section:
   - `windows`: `[{09:35-11:00}, {14:00-15:30}]` HKT
   - `block`: 5 hard blocks (pre-window, lunch, closing, AHT)
   - `expiry_safety`: `min_dte=2`, `friday_cutoff=10:00`, `skip_on_expiry_day_afternoon=true`
3. **`scripts/run_signal.py`** — added step 6 (time-window check) + step 7 (client open) + step 8 (idea with expiry safety) + step 9 (execute). New `--force` flag bypasses the gate.
4. **`src/hsi/strategy.py`** — `pick_target_expiries` now accepts `min_dte_floor` param, hard-skips expiries below it.
5. **`src/hsi/notify.py`** — `format_signal_report` accepts `time_window_decision`, shows ⛔ HELD marker if signal was suppressed by gate.

## Tradeoff
- Conservative plan only (no DTE tiering yet). The user can validate this gate against paper results first, then consider expanding to weekly options (5-9 DTE) which are 41.7% of HSI options market share.
- `--force` exists for manual override; should not be added to cron.
- Cron schedule (`run_times_hkt: ["09:35", "12:00", "15:00"]`) already aligns with the new windows: 09:35 is window-open, 12:00 is end-of-window (lunch), 15:00 is mid-afternoon window. The 12:00 slot will be blocked by lunch — keep it anyway as a "snapshot signal" run.

## Validation
- Self-test: 15/15 time-window + 7/7 expiry-safety cases PASS
- Live dry-run (Sat 22:00 HKT): correctly blocked with "Weekend (Saturday) — HKEX closed", next_window "Mon 09:35 HKT"
- Live dry-run with `--force` (Sat 22:00 HKT): bypassed, dry_run_signal_only fired (CALL 5× HK.HSI260629C25200000, est 1,110 HKD)

## Next Step Candidates (deferred)
- DTE tiering: weekly (5-9 DTE) for high-confidence, monthly (14-35) for standard, quarterly (45-90) for low-confidence
- HKEX opening auction: HSI options 9:15 vs HSI stocks 9:30 — current 9:35 window already post-stock-open, good
- ~~Wire `scripts/hsi-cron.sh` into cron at HKT 09:35/12:00/15:00 (matching run_times_hkt)~~ ✅ Done 2026-06-06
- ~~Position management: monitor open positions, exit on stop/take-profit~~ ✅ Done 2026-06-06
- ~~Logs: `logs/hsi.log` still empty (structlog → stdout only), need to add file handler~~ ✅ Fixed 2026-06-06
- ~~Daily P&L summary telegram message (sent at HKT 15:30 close)~~ ✅ Done 2026-06-06

## Cron Wiring (2026-06-06 final state)

**Signal cron** (opens new positions):
```
TZ=Asia/Hong_Kong
35 9 * * 1-5  /home/herbert/financial-assistance/hsi/scripts/hsi-cron.sh         >> .../hsi-cron.log         2>&1
0  12 * * 1-5 /home/herbert/financial-assistance/hsi/scripts/hsi-cron.sh         >> .../hsi-cron.log         2>&1
0  15 * * 1-5 /home/herbert/financial-assistance/hsi/scripts/hsi-cron.sh         >> .../hsi-cron.log         2>&1
```

**Position monitor cron** (closes positions at stop/take-profit):
```
TZ=Asia/Hong_Kong
5  11 * * 1-5 /home/herbert/financial-assistance/hsi/scripts/hsi-monitor-cron.sh >> .../hsi-monitor-cron.log 2>&1
25 15 * * 1-5 /home/herbert/financial-assistance/hsi/scripts/hsi-monitor-cron.sh >> .../hsi-monitor-cron.log 2>&1
```

**Daily P&L summary cron** (telegram report):
```
TZ=Asia/Hong_Kong
30 15 * * 1-5 /home/herbert/financial-assistance/hsi/scripts/hsi-pnl-cron.sh     >> .../hsi-pnl-cron.log     2>&1
```

- Server TZ: `America/Toronto (EDT, -0400)`. `TZ=Asia/Hong_Kong` makes the HKT times readable.
- **HSI_LIVE=1** is set in `.env` (paper account mode). Cron will place real paper orders.
- The 12:00 HKT signal slot is in the lunch block — kept as a journal snapshot (model + decision still log; trade suppressed).
- Monitor slots are AFTER each trading window ends (11:05 after morning, 15:25 before closing block). No time-window gate on monitor (closes must run even outside trading hours).
- P&L summary at 15:30 — between the 15:25 monitor and 15:30 closing block; gives clean P&L snapshot before wild closing-auction moves.

### Bug fix bundled with cron
- `src/hsi/logging_setup.py`: switched `wrapper_class` from `make_filtering_bound_logger` to `structlog.stdlib.BoundLogger` + `logger_factory=structlog.stdlib.LoggerFactory()`. This routes structlog records through stdlib logging so the `FileHandler` from `logging.basicConfig` actually receives them. Also added `force=True` to `basicConfig` for clean re-init. Result: `logs/hsi.log` now writes 3-5KB per run.

## Position Monitor (2026-06-06)

`src/hsi/position_monitor.py` (new, ~250 lines) — checks open HSI option positions and closes at stop/take-profit:
- Reads `client.positions()` from Futu, filters to `HK.HSI*` codes
- For each position: looks up entry cost from journal (`ask`/`mid` from open trade), gets current bid/ask via snapshot
- Computes P&L: `(current_bid - entry_cost) / entry_cost`
- If P&L <= -50% (stop) or >= +150% (take): place SELL limit at bid
- If bid=0 (no buyer): skip + warn (don't force-close into illiquidity)
- Journals each action to `trades-{date}.jsonl` with `kind: monitor` and action label
- `dry_run` mode by default; `HSI_LIVE=1` enables actual closing orders

## Daily P&L Summary (2026-06-06)

`src/hsi/pnl.py` + `scripts/daily_pnl.py` + `scripts/hsi-pnl-cron.sh` (new):
- `compute_daily_pnl()`: matches `kind: monitor CLOSE_*` rows back to their opening `kind: trade` rows by code; computes realized P&L as `(exit_bid - entry_ask) * qty * lot_size`
- Unrealized P&L: live `client.positions()` × current snapshot bid, minus journal entry
- `format_pnl_report()`: telegram-friendly output with realized/unrealized/net, win-rate, per-trade breakdown
- Output: 4-section report (Realized, Open, Totals) sent at HKT 15:30 via Telegram

Example report (synthetic, for testing):
```
💰 HSI Daily P&L — 2026-06-06

📊 Realized (closed today)
  Closed: 2  (wins 1 / losses 1, win-rate 50%)
  Net:    +$100 HKD
  🔴 HK.HSI260629C25200000 × 5  CALL  222→185  -185 HKD (-16.7%, CLOSE_STOP)
  🟢 HK.HSI260629P25000000 × 3  PUT   180→275  +285 HKD (+52.8%, CLOSE_TAKE)

📈 Open positions (unrealized)
  🟢 HK.HSI260702C25300000 × 2  CALL  entry 150  bid 180  +60 HKD (+20.0%)

🧮 Day total
  Realized:   +$100 HKD
  Unrealized: +$60 HKD
  Net:        +$160 HKD
```

## Monday's First Live Run — Complete Timeline (HKT)

```
09:35  signal cron → may open CALL/PUT paper positions
11:05  monitor     → closes any position that hit stop/take in morning
12:00  signal cron → lunch block, no new trade
15:00  signal cron → afternoon window, may open more
15:25  monitor     → final check before closing block
15:30  P&L summary → telegram report with realized + unrealized P&L
```

All trades journaled to `hsi/memory/trades/trades-YYYY-MM-DD.jsonl`. Performance visible via Telegram reports + journal + Futu paper account UI.
