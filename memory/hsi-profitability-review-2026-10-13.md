---
title: HSI profitability review 2026-10-13 — s5 PUT edge, CALL bleed, s1 starved
date_modified: 2026-10-13
tags: [hsi, profitability, s5-explore, s1-control, review, mirofish]
status: active
related: [hsi-multi-strategy-plan-2026-08-17, hsi-m4-promotion-2026-08-27, hsi-explore-scaleup-2026-10-09, profitability-research-round2-2026-08-14, mirofish-hsi-rehearsal-pilot-2026-08-18, mirofish-top-layer-2026-09-09]
---

# HSI profitability review (2026-10-13, journal replay, no simulator)

84 journal files (`~/financial-assistance/hsi/memory/trades/trades-2026-06-05..2026-10-13.jsonl`).
Close rows = `kind:monitor + status:CLOSED`, deduped by `order_id` (Aug 7/10 double-count rule).

## Realized history (dedupe, excl expired/unreal)

| Sleeve | n | W/L | Net (HKD) | avgW | avgL | Expectancy |
|---|---|---|---|---|---|---|
| pre-attribution (s1 predecessor, all PUT) | 8 | 2/6 | −2,045 | +398 | −473 | −256/fill |
| s5_explore closed (2026-09-04→10-13) | 21 | 10/11 | **+209** | +63 | −38 | **+10/fill** |
| s5_explore incl. auto-expired CALL (`HK.HSI261009C24600000`, exp 10-09, −190) | 22 | 10/12 | +19 | +63 | −40 | +1/fill |
| TOTAL closed | 29 | 12/17 | −1,836 | — | — | — |

Uncounted: 2 Jun CALLs (`HK.HSI260629C25200000` qty5 ask222 + `...C24800000` qty5 ask238, both SUBMITTED, never closed) ≈ −2,300 expired-worthless. True all-time ≈ −4,100 + unreal on 2 open s5.

## s5 split that matters

- **PUT: n=12, net +518, WR 75%. CALL: n=9 closed net −309 + 1 expired −190 → −499.**
- PUT-only expectancy ≈ +43/fill; CALL ≈ −45/fill (−499/11). The day-lean PUT picker works; CALL explore donates.
- Exits (s5): TAKE 3 trades +436 (avg +145) · TRAIL 4 trades +149 (avg +37) · STOP 5 trades −355 (avg −71) · DTE_URGENCY 6 trades −18 (scratch) · GIVEBACK 3 trades −3 (scratch).
- Winners come from TAKE/TRAIL; DTE-urgency/time-stop already saves dead trades at ~breakeven. Do not loosen it.
- Old book: 6 STOPs avg −473 vs 2 TAKEs avg +398 — classic naked-long negative expectancy (stop slippage −26..−84% documented in [[hsi-multi-strategy-plan-2026-08-17]]).

## s1 starvation (last ~30 sessions, 825 s1 decisions)

- final_prob mean 0.4952, sd 0.0173, max confidence 0.107 vs gate 0.15 → **0/825 pass conviction; 719 HOLD, 78 PUT / 28 CALL gated**.
- Blend cancels (model ~0.63 vs TA ~0.26) + ~28% dead-weight filler signals (econ_events sd=0, volatility sd 0.02, fundamental sd 0.01) + EWM-span-3 + relative combine compress variance. Matches [[hsi-explore-scaleup-2026-10-09]] diagnosis (838 decisions, 86% NO_EDGE).

## MiroFish state (2026-10-13, read-only check)

- HSI rehearsal: advisory-only risk gate (panic≥0.6 or sentiment≤−0.4 → risk_off), cron `0 6 * * 1-5` guarded `MIROFISH_ENABLED=0`. Only 2 dryrun runs (2026-08-18). Zero live runs. `/mirofish` HSI card shows stale/none.
- Sidecar UP (127.0.0.1:5001, 16 sims, latest FM SPY CPI 09-11; frontend 3900 200). FM pilot is the active budget user (167KB gateway-usage, Oct-12). HSI seeds fresh (news_sentiment.jsonl + HK_HSI state Oct-13 03:45).
- One-off manual rehearsal possible TODAY (infra yes, policy no — unvalidated advisory only, do not size on it):
  `MIROFISH_ENABLED=1 MIROFISH_MAX_ROUNDS=10 MIROFISH_SEED_DAYS=3 ... python3 scripts/mirofish-rehearsal.py <dashboard-url> $INGEST_API_KEY`
- Trusting the gate needs explicit approval + 2–4wk measurement per pilot doc.

## Web-research deltas (Oct-2026 pass, subagent)

- VHSI ~17 (low percentile; 2025 range 16.5–47, factsheet close 17.58). Long premium wants cheap vol: gate longs to VHSI/IV-rank low, veto 1–2d after spike >25.
- HSI is China-beta (SPX corr ~0.3, falling) — overnight edge is T+1 futures return + SGX A50/HSCEI lead, not SPX. First-30-min + lunch-break structure is the intraday signal.
- Weeklies (spot+next only) sit in max-theta zone; 4–11 DTE naked = fastest decay. Weeklies only for <2d holds; else monthly 14–30 DTE or debit spread. Mini-HSI (HK$10/pt) = 1/5 size for tests.
- Fix never-fires without lowering into noise: per-signal sd+corr audit → drop >0.8 pairs; log-odds sum not prob mean; agreement-count/max-conviction or rolling top-decile percentile gate + temperature scaling; regime multiplier not 11th additive signal.

## Recommendations (ordered, smallest first)

1. **PUT/CALL split + CALL kill (config-only, today):** dashboard sleeve×direction already computable; set explore to PUT-lean-only or qty CALL 0 until n=100. Saves ~−34/fill on ~40% of fills.
2. **Keep what works:** TAKE 50% / TRAIL / DTE-urgency time-stop unchanged (they produce the +209). Day-session execution only; no pre_open/AHT closes (already Phase-2 gated).
3. **Cheap-vol filter (1 line):** veto new longs 1–2d after VHSI spike; prefer VHSI <20th pct entries. Backtest on journal IV first.
4. **Signal variance repair (1d):** audit 9-signal sd/corr → drop/replace dead pair; log-odds combine; rolling top-decile gate + temperature scale. Guarantees flow without lowering 0.15 into noise.
5. **Feature swap (2wk):** add T+1 overnight fut return + A50/HSCEI lead; drop 2 lowest-IC oscillators.
6. **Construction (1wk):** Mini-HSI + vertical debit spread pilot (cuts debit 40–60%, survives gaps); stop on underlying (−0.7× expected move / −1.5× ATR) not premium %.
7. **MiroFish:** one-off rehearsal for current 2 open s5 (manual cmd above) as context; cron re-arm + gate trust only after approval + 2–4wk shadow.
8. **Sample-size discipline:** no promotion/demotion on n=21 (SE ±20pp). Keep ≥100-trade / 20-trade-window rules from [[profitability-research-round2-2026-08-14]] and sleeve-registry kill rules.

## Caveats

- n=21–22 → PUT/CALL split is suggestive, not proven (correlated same-session fills, strike-selection drift, 3-open cap). Re-verify at n=50/100.
- All closes are paper SIMULATE fills (entry ask / exit bid + real spread); live slippage distribution wider.

## Implementation (2026-10-13, user-approved #1)

- **Upstream (`~/financial-assistance/hsi`, live on next HKT cron — runs from working tree):**
  - `config/settings.yaml`: `explore_fill.allowed_directions: ["PUT"]` (revert: `["PUT","CALL"]`; missing key = allow both).
  - `src/hsi/explore.py`: `is_direction_allowed()` pure gate (fail-open) + self-check asserts.
  - `scripts/run_signal.py` §12b: CALL-lean explore suppressed via `explore_fill_direction_blocked` log; falls through to the normal HOLD/NO_EDGE skip (no double-skip, all safety gates unchanged, s1 untouched).
- **Dashboard (this repo, needs image rebuild + rollout to show live):**
  - `lib/hsi.ts`: `fillDirection()` (explicit direction → Futu-code parse → "?"); `HSISummary` += `s5PutFills30d/s5CallFills30d` (both Mongo + file paths); `HSIStrategyPnL` += `putTrades/putRealized/callTrades/callRealized`.
  - `app/hsi-options/page.tsx`: header `s5 explore fills (30d)` now `N (P x/C y)`; strategy cards show PUT/CALL line.
  - `tests/hsi.test.ts`: `fillDirection` unit + split invariants. Verified: 8 pass, `tsc` clean, real-journal check (30d: 18 fills P10/C8; s5 PUT 12/+518 vs CALL 10/−499).
