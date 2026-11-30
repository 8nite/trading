# REJECTED — 2026-06-08 m1-relaxed attempt

**Status: REJECTED 2026-06-14 — do NOT use as production strategies.**

## What these were

Three `.pine` files were placed in `signal-api/strategy/` on 2026-06-08 without going through the optimization state machine, backtest ladder, or memory protocol:

| File (archived) | Symbol | Change from production | Backtest evidence |
|---|---|---|---|
| `BTCUSD_v2026-06-08-m1-relaxed.pine` | BTCUSD | M1, both directions, MinTP 0.05% (was H1, shorts-only, MinTP 0.70%) | None |
| `SPX500_v2026-06-08-m1-session-fix.pine` | SPX500 | M1, both directions, MinTP 0.20% (was shorts-only, MinTP 0.60%) | None |
| `USDINDEX_v2026-06-08-m1-relaxed.pine` | USDINDEX | M1, both directions, MinTP 0.03% (was H1, shorts-only, MinTP 0.10%) | None |

## Why rejected

1. **No backtest evidence** — files bypassed the 6-stage backtesting ladder (`memory/AGENTS.md` Section 3).
2. **No optimization state entry** — `optimization-state.json` was not updated; the optimization state machine has no record of these candidates.
3. **No memory note** — durable knowledge protocol violated.
4. **Different strategy family** — they attempt M1 relaxations of strategies that were deliberately promoted as H1 (or M1 with different parameters) after passing 3 gates on 2026-04-26 (BTCUSD, USDINDEX, WTI) and 2026-05-22/05-11 (XAUUSD, SPX500).
5. **Silent-deployment risk** — `internal/strategy/runtime/runtime.go:90` picks the alphabetically-last file when multiple files match a symbol prefix. The new "m1-relaxed" / "m1-session-fix" files are alphabetically last, so they would have won on the next configmap rollout and silently replaced the production configs.

## What happens if you want to re-attempt

If you genuinely want to test M1 relaxations of these symbols, the proper workflow is:

1. Copy the production `.pine` to `releases/pine/<SYMBOL>/vYYYY-MM-DD-m1-relaxed-test/tradingview-script.pine`
2. Update `optimization-state.json` with a new candidate entry pointing to the parent
3. Run the 6-stage backtest ladder via the optimization state machine
4. Pass at least the exploratory + confirmation gates with N>=5 and PF>=1.0
5. Write a memory note documenting the experiment
6. Only then copy the winning variant into `signal-api/strategy/<SYMBOL>_vYYYY-MM-DD-label.pine` (replacing the old one)

## Active production files (the ones these would have replaced)

- `signal-api/strategy/BTCUSD_v2026-05-28-h1.pine` — promoted 2026-04-26 (gates: 13/19/21 trades, PF 1.47/1.40/1.32)
- `signal-api/strategy/SPX500_v2026-05-11-shorts-only.pine` — promoted 2026-05-11
- `signal-api/strategy/USDINDEX_v2026-05-28-h1.pine` — promoted 2026-04-26 (gates: 4/6/9 trades, PF Inf/3.19/1.11)
