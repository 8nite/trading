# MT4 long-history validation harness (architecture B3)

Re-validates the 5 live MT4 strategies over 10-20y of **daily** yfinance data
using a simple daily-python port of the live S&R consolidation-zone breakout
rules. **No live Pine files are changed** (sha256-proven; the harness only reads
them to port the rules).

Fulfills validation assertions **VAL-MT4-012, 013, 014, 015, 020**.

## Files

| File | Role |
|---|---|
| `strategies.py` | Per-symbol config ported faithfully from `signal-api/strategy/*.pine` |
| `data.py` | yfinance fetch + offline cache + graceful failure handling (429 backoff, renamed symbol) |
| `evaluator.py` | Daily-python zone-breakout evaluator (faithful, lookahead-free port of the Pine rules) |
| `metrics.py` | PF/WR/DD computation + quantstats tearsheets + summary table |
| `harness.py` | CLI: fetch → evaluate → tearsheets → truncation check → verdict doc |
| `test_harness.py` | Self-tests: determinism, prefix-truncation invariance, no-lookahead, failure handling, offline reproducibility |
| `cache/<SYM>.csv` | Cached daily data (one fetch, then offline) |
| `output/` | tearsheets, summary, per-strategy trades |

## Run

```bash
# Use the dashboard .venv (has yfinance + quantstats).
VENV=/home/herbert/trading-dashboard/.venv/bin/python
cd /home/herbert/signal-algo-trade/scripts/long_history

$VENV test_harness.py                 # self-tests (no network)
$VENV harness.py --years 20           # fetch + full pipeline
$VENV harness.py --offline            # cache-only re-run (VAL-MT4-015)
$VENV harness.py --simulate XAUUSD:429 --cache-dir /tmp/empty   # 429 fault (VAL-MT4-020)
$VENV harness.py --simulate WTI:renamed --cache-dir /tmp/empty # renamed-symbol fault
```

## Verdicts (full 20y, 2026-08-21)

| Symbol | Trades | PF | Verdict |
|---|---|---|---|
| XAUUSD | 62 | 1.365 | edge holds |
| WTI | 61 | 1.141 | degrades |
| SPX500 | 181 | 1.032 | degrades |
| USDINDEX | 80 | 1.038 | degrades |
| BTCUSD | 117 | 0.773 | fails |

Full report: `memory/long-history-verdict-2026-08-21.md`.

## Daily-bar adaptations (documented, not lookahead)

- Intraday trading-session filter is a no-op on daily bars.
- One position at a time (no pyramiding / same-bar reversal) — conservative vs Pine.
- `min_sl_ticks` converted to price via the live broker `tick_size`.
- Bar-gap stop-fill (architecture B2, the live engine behavior) applied: a bar
  that opens beyond the stop fills at the open (worse), not the trigger.
