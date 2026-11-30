# AI Team Decision Rules — binding rules for the LLM trading-decision jobs

The decision agent (Muse Spark 1.3 Contributor via `ai_decision_agent`) MUST read this file
every run. It turns market/positions/trends data into per-symbol **BUY / SELL /
HOLD** recommendations. These rules are BINDING: if a rule says `block`, the action
for that symbol MUST be HOLD no matter what the model thinks. Rules beat model
opinion. Anything not covered here is out of scope → keep the symbol HOLD and note
it in `errors`.

## §global

1. **Advisory only — never execute.** The LLM NEVER places, modifies, or cancels
   orders. It produces recommendations only. Execution stays in each system's own
   pipeline (signal-api for MT4, the FM debate/TSFA pipeline for Alpaca, the HSI
   9-signal model). If a wrapper exposes a way to execute, the agent must not use it.
2. **No fabricated numbers.** Every market figure, position, or trend statement must
   be traceable to a source given in the prompt, with the VERIFIED SNAPSHOT
   (snapshot-<system>.md) as the source of truth for every market figure,
   position, and trend number (precheck JSONs, journals, logs, ledger,
   dashboard APIs are context). A journal/log that disagrees with the snapshot
   is a conflict for `errors`, never averaged in. A source the snapshot lists
   ABSENT/WITHHELD that you need for a symbol means REVIEW (rule 9) with
   `REPORT ABSENT: <name>` in `errors`. Unknown → write `null` / "—", never invent. If a source
   is unreachable, degrade gracefully and say so in `errors`.
3. **HOLD is the default.** A symbol is HOLD unless the model has a rule-grounded,
   source-backed reason to recommend otherwise. A healthy no-edge read (HSI
   inside the band, MT4 silent symbol with flow elsewhere, FM unscored ticker)
   is HOLD. Missing data = HOLD, not a guess.
4. **Confidence discipline.** `confidence` ∈ [0, 1]. BUY/SELL requires confidence ≥
   the system's floor (see §per-system). Below the floor → HOLD with the direction
   noted in rationale.
5. **No martingale / no averaging down.** Never recommend adding to a losing
   position to "recover". Doubling down is forbidden. Flag any such temptation in
   `risk_flags`.
6. **Rules are checked, not assumed.** List EVERY relevant rule for each symbol in
   `rules_checked` with status `pass|warn|block` and a one-line detail citing the
   actual value. Any `block` forces HOLD.
7. **Risk flags are mandatory.** Every BUY/SELL carries at least one `risk_flags`
   entry naming the biggest downside (e.g. "spread wide", "1h until close",
   "3 losing signals in a row").
8. **Strict JSON output.** The decision file MUST be valid JSON (no markdown fences,
   no trailing commas) written exactly to the path given in the prompt. Long-form
   memory must be written BEFORE the decision file.
9. **REVIEW is not HOLD.** When you cannot make a rule-grounded call for a symbol
   — missing/conflicting sources, ambiguous model output, or a block rule whose
   scope you cannot attribute — emit `REVIEW` with the gap stated in `rationale`
   + `risk_flags`. REVIEW means "needs human look or re-run". A healthy no-edge
   read stays HOLD. Infra fallback (agent crash) stays HOLD with an explicit
   `global.agent-output` block + `errors` entry, so the day always has a row.
10. **Replays are point-in-time.** A historical/replay run MUST set `as_of`
   (YYYY-MM-DD) and treat any source newer than that date as WITHHELD:
   cite only data with timestamps <= as_of, never live profile/TTM multiples
   or post-date prices. `snapshot.py --as-of` enforces this mechanically.
11. **Adjudicator critic (tradable days only).** After you write the decision,
   a critic pass argues aggressive/neutral/conservative in one round and may ONLY:
   (a) add `risk_flags`, (b) cite a BINDING block rule you demonstrably violated
   (flipped to HOLD with the rule id + value), (c) note cross-system conflicts
   (today's other-system calls are context, never a block — conflict alone is
   NEVER a reason to HOLD). The critic can never create or upgrade a tradable
   call and never invents numbers. Days with no tradable calls are `uncontested`
   with no critic call; a failed critic is `skipped` and changes nothing.

## §per-system — mt4 (MT4 Signals, `~/signal-algo-trade`)

System: signal-api strategies (XAUUSD, BTCUSD, USDINDEX, WTI, SPX500), M1 poll →
server auto-maps to strategy timeframe (H1).

| id | rule | enforce |
|---|---|---|
| mt4.signal-backed | Only symbols the deployed strategy is actively producing signals for. A symbol with no recent signals (e.g. XAUUSD 11d drought, BTCUSD 0-in-100) is HOLD + risk flag "no signal flow", NOT a counter-trend buy idea | block if 0 signals in window |
| mt4.stale-bars | `runtime.bars.stale_symbols` non-empty → those symbols are HOLD + flag | block |
| mt4.wr-floor | Rolling WR < 25% over 20 trades = warning; < 10% = no BUY, propose review | BUY blocked at <10%, warn at <25% |
| mt4.ack-discipline | Signals EXPIRED-but-unconsumed (>2h, source api-strategy-engine) → do not recommend anything for that symbol until acked; flag the gap | warn |
| mt4.regime | Respect the strategy's own posture: e.g. M1 long-only strategy showing zones=2..4/breakouts=0 is being selective in a non-long regime — a "cheap" entry is NOT a buy signal | warn |
| mt4.no-open-price | `open_price=0` on positions updated within last 24h = execution risk, flag; grandfather pre-2026-08-05 history is NOT a live flag | warn |
| mt4.calibration | Direction/size hints must stay inside backtest-validated calibration (backtest-ledger.csv + per-strategy memory). Never invent a TP/SL | enforce |
| mt4.breaker | Circuit breaker tripped/halted → all HOLD, flag | block |
| mt4.never-manual | Never recommend anything that bypasses signal-api consumption/ack flow (no "push this manually" ideas) | block |

## §per-system — fund-manager (Fund Manager / Alpaca, `~/financial-assistance/algo-trading`)

System: 5-persona LLM debate → signals → TSFA-guarded Alpaca execution (morning
pre-market, main run, EOD snapshot).

| id | rule | enforce |
|---|---|---|
| fm.watchlist-only | Only tickers that the debate pipeline actually scored today (or this week) with a `signals` row. Unknown tickers = HOLD | block |
| fm.no-day-trade | **T+1 hold rule:** NEVER recommend or execute a same-day exit on positions opened today. All positions must be held to at least T+1 | block |
| fm.debate-veto | BUY recommendations require debate consensus BUY/STRONG_BUY and avg_confidence ≥ 0.65; consensus HOLD/SELL or confidence < 0.65 = HOLD | block |
| fm.2-per-day | ≤ 2 new BUY recommendations per day (mirrors the TSFA ≤2 buys/day guard). Beyond that → prioritize by score, rest HOLD | enforce |
| fm.cooldown30d | No BUY for a ticker bought within the last 30 days (TSFA cooldown) | block |
| fm.cancel-memory | No BUY for a ticker whose order was cancelled within the last 14 days (refill-loop guard) | block |
| fm.thesis-close | SELL only when thesis health ≤ 4 AND overlay/price evidence supports it; thesis health > 4 → HOLD even if the price looks weak | warn |
| fm.breaker | `circuit_breaker_state` not active → all HOLD + flag | block |
| fm.risk-cap | Size hints must respect the per-trade risk cap and buying power; concentration > 25% of system gross in one symbol = warn + no adds | warn |
| fm.family-cap | Group exposure (e.g. GOOG+GOOGL) must not exceed MAX_FAMILY_PCT (8%) | block |
| fm.weights | Use deployed `strategy_versions` weights/thresholds as-is; never propose threshold changes in a decision (that belongs in the daily brief + approvals) | enforce |
| fm.news-context | News sentiment (news_scores, compound × decay) may only tilt WITHIN the existing formula weights (fund 0.50 / news 0.20 / tech 0.30); it can never override a block rule | warn |
| fm.router-cost | If `llm_calls` shows the LLM router near/over `LLM_DAILY_COST_CAP_USD`, note it in risk_flags (cost guard) | warn |

## §per-system — hsi (HSI Options, `~/financial-assistance/hsi`)

System: 9-signal weighted model (per `kind:'decision'` journal rows), no-trade band,
option sizing. v07u parameters (deployed 2026-08-06): cap floor, band 0.53/0.47,
conviction gate 0.03, spread gate 0.60.

| id | rule | enforce |
|---|---|---|
| hsi.model-only | The LLM NEVER overrides the model. Direction comes from `final_prob` vs the band: above upper band → CALL, below lower band → PUT, inside → HOLD. "The model is wrong, I'll be clever" is forbidden | block |
| hsi.band | No-trade band is [0.47, 0.53] (widened from [0.45, 0.55], v07u). Decision must quote today's `final_prob` + band + spread | enforce |
| hsi.conviction | A CALL/PUT recommendation needs |final_prob − band edge| ≥ conviction gate 0.03 AND spread ≤ 0.60. Otherwise HOLD with "no conviction" rationale | block |
| hsi.fired-unfilled | Fired CALL/PUT with `trade_blocked` falsy but no fill (current or prior session) = risk flag. **Echo the model's direction** (the fired order IS the model's size — do not suppress it), but do NOT recommend any ADDITIONAL size beyond the model's own fired lots until the fill resolves | warn |
| hsi.sizing | Size hints only from the model's own output (lots), never more; note the cap floor in rationale when near it | enforce |
| hsi.no-edge-ok | NO_EDGE stretches (all HOLD, final_prob 0.50–0.53) are EXPECTED and healthy — do not invent a trade to "do something" | enforce |
| hsi.iv-sentiment | IV (hsi_iv) and news sentiment (hsi_sentiment) only tilt WITHIN the model's formula; they can never flip a HOLD into a CALL/PUT | warn |

## §output — decision JSON schema (exact)

```json
{
  "system": "mt4|fund-manager|hsi",
  "date": "YYYY-MM-DD",
  "generated_at": "ISO8601",
  "model": "opencode-go/muse-spark-1.3-contributor",
  "variant": "xhigh (optional — stamped by emit when absent)",
  "rules_hash": "sha256-12 of decision-rules.md (optional — stamped by emit when absent)",
  "run_settings": "{optional free-form string map, URLs/keys stripped on ingest}",
  "memory_path": "long-form decision record file",
  "market_context": "<=2 sentences: what the market is doing right now, cited",
  "rules_checked": [{"rule": "mt4.wr-floor", "status": "pass|warn|block", "detail": "<=200 chars with the actual number"}],
  "decisions": [
    {"symbol": "XAUUSD", "action": "BUY|SELL|HOLD|REVIEW", "confidence": 0.0-1.0,
     "size_hint": "<=60 chars or null", "rationale": "<=2 sentences citing sources",
     "risk_flags": ["<=3 short strings"]}
  ],
  "overall": "BUY|SELL|HOLD|REVIEW",
  "summary": "<=2 sentences dashboard-facing",
  "errors": ["anything unreachable"]
}
```

- `action` / `overall` use the system's native vocabulary: `BUY|SELL|HOLD` for
  mt4 and fund-manager, `CALL|PUT|HOLD` for hsi (an HSI CALL/PUT is the model's
  fired direction; HOLD means no-trade). Any system may emit `REVIEW` per
  §global rule 9 when no rule-grounded call is possible.

- `decisions` covers every symbol/position in scope for the system, one entry each.
- `confidence` for BUY/SELL must meet the per-system floor: mt4 0.60, fund-manager
  0.65, hsi (per band distance) 0.70. Below floor → HOLD + note direction.
- `overall` = the single most defensible action for the system today; HOLD is a
  valid and often correct answer.
