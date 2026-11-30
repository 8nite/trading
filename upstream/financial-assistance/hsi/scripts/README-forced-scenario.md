# HSI Forced-Scenario & Pinned-Input Test Harness

A deterministic, offline replay and forced-scenario test harness for the HSI options trading lab (`~/financial-assistance/hsi`).

## Purpose

The harness enables reproducible testing of:
1. **Decision Engine (`hsi.decision.decide`)**: Multi-factor signal aggregation, confidence scaling, threshold triggers, and trade gating against pinned synthetic factor vectors.
2. **Position Monitor (`hsi.position_monitor.monitor_positions`)**: Position close rules, min-hold suppression, stop-loss / take-profit bypasses, noise-band filtering, and trailing giveback sequences against synthetic mark trajectories.
3. **Cooldown & Sleeve Isolation**: Multi-loss cooldown breaker, strategy sleeve tags (`s1_control`, `s2_spread`, `s4_ivsell`), and s1 invariant reproducibility.

All without live FutuOpenD dependencies, network calls, market data feeds, or pollution of production journals in `memory/trades/`.

---

## One-Command Invocations

### Run All Scenarios (CLI)
```bash
cd ~/financial-assistance/hsi
uv run python scripts/forced_scenario.py --all
```

### Run All Scenarios with JSON Output & Multi-Run Determinism Check
```bash
cd ~/financial-assistance/hsi
uv run python scripts/forced_scenario.py --all --repeat 3 --json
```

### Run a Single Scenario
```bash
cd ~/financial-assistance/hsi
uv run python scripts/forced_scenario.py --scenario conflicted_signals
uv run python scripts/forced_scenario.py --scenario min_hold_throttle
uv run python scripts/forced_scenario.py --scenario giveback_close
uv run python scripts/forced_scenario.py --scenario reentry_cooldown
uv run python scripts/forced_scenario.py --scenario degenerate_guard
uv run python scripts/forced_scenario.py --scenario s1_invariance
```

### Run Standard Pytest Suite
```bash
cd ~/financial-assistance/hsi
uv run pytest tests/ -v
```

---

## Architecture & Guarantees

- **Deterministic**: Given identical pinned inputs, scenarios produce byte-identical outputs across repeated runs.
- **Zero Journal Pollution**: All scenario executions and sidecar state writes are directed to isolated scratch paths (e.g. `data/state/_scratch/` or pytest temp directories). Production paths (`memory/trades/` and `data/state/`) remain completely unmodified.
- **Fast Execution**: Entire test suite executes in < 2.0 seconds on a 4-CPU environment.
- **Black-Box Mocks**: `MockFutuClient`, `MockQuoteContext`, and `MockTradeContext` simulate quote snapshots, position queries, limit orders, and cancellations offline.
