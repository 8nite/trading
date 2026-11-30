# algo-trading

Python Fund Manager equity system.

## Purpose

Daily candidate pipeline:

ETL → composite scoring → LLM debate/decision → paper execution,

with new oversight layers added on top (calibration, decision journal, risk debate).

## Key modules added 2026-08-21

### `signals/calibration.py`

Rank-transform + Platt/isotonic probability calibration; rank-IC inverse-variance ensemble weights.

Flag: `CALIBRATION_MODE` (default **off**). A recent Platt fit showed a negative slope on current label history, so calibration stays disabled until label history improves. When off, the legacy blend runs unchanged.

### `ai/llm_io.py`

Structured-output ladder used by ALL LLM calls in this repo. Model: `opencode-go/deepseek-flash` (DeepSeek V4.1 Flash) only.

### `ai/decision_journal.py`

Pending→resolved decision reflection with realized alpha vs SPY/QQQ benchmarks.

Flag: `FM_DECISION_JOURNAL` (default **off**).

### `ai/risk_debate.py`

Aggressive/conservative/neutral proposals plus deterministic hard-constraint clamps: closes-before-opens and daily loss limit.

Flag: `FM_RISK_DEBATE` (default **off**).

## Running

Use the repo virtualenv — always invoke via `.venv/bin/python`:

```bash
.venv/bin/python main.py          # daily pipeline entry point
.venv/bin/python -m pytest        # test suite (~369 tests)
```

Always exercise dry-run mode before any live path.

### Core order persistence and recovery

Core orders use a write-ahead `core_order_intents` decision snapshot that is
read back before broker submission. Synchronization reconciles cumulative fills
within the exact client/broker epoch, converges the local order, `core_state`,
and one canonical core ownership row, and keeps closed history immutable.
Authoritative fill time is repaired once and then immutable; partial fills also
retain their first-observed time for whole-sleeve T+1 checks. Missing or
conflicting provenance/truth fails closed without inventing state or fills.

For the fixture-only local safety gate, with live integrations unset, run:

```bash
env -u FM_LIVE_QUOTE_SMOKE -u RUN_LLM_INTEGRATION \
  PYTHONDONTWRITEBYTECODE=1 \
  .venv/bin/python -m pytest -q --strict-markers -p no:cacheprovider -ra
```

## Flag policy

All new behavior added in the 2026-08-21 mission is behind default-OFF flags (`CALIBRATION_MODE`, `FM_DECISION_JOURNAL`, `FM_RISK_DEBATE`). Unsetting a flag restores previous behavior exactly.
