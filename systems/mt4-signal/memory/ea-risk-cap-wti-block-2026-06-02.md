---
date_modified: 2026-06-02T01:50:00Z
tags: [ea-config, live-ops, risk, wti, blockers]
related: [[MT4-Executor-EA]], [[Troubleshooting-and-Known-Issues]], [[Algo-Trading-Architecture]]
---

# EA Risk-Cap Block on WTI Trades — 2026-06-01/02

## Symptom
Daily monitor (2026-06-01 13:01 EDT) reported EA skipping every WTI signal:

> `Skipping trade: estimated risk 83.00 exceeds cap 64.98 (1.00% of balance)`
> `SL distance ($0.878) × 0.10 lots on ~$6,498 balance = $87.80 risk vs $64.98 cap`

## Root Cause
- `EA_LOTS=0.10` was set explicitly in `signal-api/k8s/deployment.yaml` (line 75)
- That override was applied at some point (no git history in repo) — possibly to match the 2026-04-10 broker-minimum default or to size WTI adequately when the optimized WTI M1 strategy was promoted on 2026-05-29
- The 0.10 lot size worked while the balance was ≥ ~$8,770 (1% cap ≥ $87.70)
- Drawdown on the live account (~$6,498) made 1% cap = $64.98, which is below the 0.10-lot risk of $87.70 at observed WTI SL distances
- EA correctly enforces `g_cfgMaxRiskPct = 1.0%` per `ResolveOrderLots`/`EstimateRiskMoney` in `SignalExecutor.mq4` (lines 819–906). It does **not** auto-size lots down to fit cap — it rejects the trade.

## Fix Applied (2026-06-02 01:50Z)
Lowered `EA_LOTS` from `0.10` to `0.07` in `signal-api/k8s/deployment.yaml` and applied via `kubectl set env deployment/signal-api -n algotrade EA_LOTS=0.07`.

| | Before | After |
|---|---|---|
| `EA_LOTS` (k8s env) | `0.10` | `0.07` |
| WTI risk at SL=$0.877 | $87.70 | $61.39 |
| 1% of $6,498 balance | $64.98 | $64.98 |
| Margin | -35% (over cap) | +5.5% (under cap) |

### Why 0.07 (not 0.05 or 0.10 retention + cap raise)
- **0.10 retention** would require raising `EA_MAX_RISK_PCT` from 1.0% → 1.5%. That's a **policy change**, not a config fix. Held back pending operator decision.
- **0.05** is overcautious — cuts position size 50% for marginal cap margin. Not warranted.
- **0.07** maintains 70% of the original size, fits under the existing 1% policy, and tolerates WTI SL up to ~$0.93. Acceptable.

### Why no MT4 restart was needed
The EA calls `FetchConfig()` on every `MaybeRefreshInstruments()` tick (line 318). Refresh interval is `g_cfgInstrumentRefreshMin` (default 5 minutes per `instrument_refresh_min`). So the new value propagates to the running EA within ~5 min of the k8s rollout — no manual MT4 intervention required.

## Verification
- `kubectl rollout status deployment/signal-api -n algotrade` → `successfully rolled out`
- New pod `signal-api-7958644d5b-8f5nv` (1/1 Running, 0 restarts, age ~45s)
- `GET /api/v1/config` returns `{"lots": 0.07, "max_risk_pct_of_balance": 1, ...}`
- Pod env: `EA_LOTS=0.07` confirmed via `kubectl get deployment`

## Action Items / Outstanding Decisions
1. **WAIT for next WTI signal and verify EA executes it** (next monitor run). If the SL distance is > $0.93, the 0.07 size will still exceed cap — and we'd need to either go to 0.06 or raise cap.
2. **Long-term: top up account to ≥ $8,770** to restore 0.10-lot size at 1% cap. Or accept 0.07 as the new WTI standard.
3. **Consider auto-sizing in EA** (e.g., reduce `g_cfgLots` automatically when `EstimateRiskMoney > maxRiskMoney`). Requires MQL4 edit + MT4 terminal recompile — out of scope from this machine.
4. **Document why 0.10 was originally chosen** (likely May-29 deployment of optimized WTI strategy — see `deployment-2026-05-28.md`). Add a one-line comment in `deployment.yaml` so future operators don't have to rediscover this.

## Related Notes
- `MT4-Executor-EA.md` documents `lots=0.01` as default — 0.10 was always a deliberate override
- `SignalExecutor-Workflow.md` (2026-04-10 incident) is the historical analog: placeholder WTI placed at 0.10 broker minimum. Today is a different root cause but same lot number.
- `signal-api-hardening-2026-05-30.md` introduced a **server-side risk engine** (`internal/risk/engine.go`) with `RISK_MAX_POSITIONS_PER_SYMBOL=1` and `RISK_MIN_SIGNAL_INTERVAL_SEC=120`. It runs **pre-publication** on signal-api, not at the EA. So the 1% cap being hit is purely **EA-side** (`EstimateRiskMoney` in MQL4) — not blocked by the server risk engine.
