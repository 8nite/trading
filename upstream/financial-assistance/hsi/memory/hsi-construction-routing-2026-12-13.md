---
title: HSI construction routing (buy/sell × call/put) + monitor identity-clobber fix
date_modified: 2026-12-13
tags: [hsi, options, construction, spreads, premium-selling, eod-flatten, bugfix, sleeves]
status: active
related: ["[[hsi-eod-flatten-2026-10-19]]", "[[hsi-profitability-levers-2026-11-14]]", "[[hsi-pnl-reconcile-s1-cap-2026-11-20]]", "[[sleeve-registry]]", "[[MEMORY]]"]
---

# HSI construction routing — which option to place, buy or sell, and when

User direction (2026-12-13): place different options (CALL/PUT × BUY/SELL) to
maximize profit / minimize risk instead of always buying one naked leg.

## Reality check first: the live path is BUY-only single-leg

- `src/hsi/strategy.py:build_trade_idea` picks ONE option (delta target);
  `src/hsi/execution.py:263` places `side="BUY"` always. No combo/multi-leg
  order support anywhere in `client.py`.
- Named sleeves are NOT what their names say live:
  - `s2_spread` live = naked BUY, 30–45 DTE, 30Δ (longer-DTE variant of s1).
  - `s4_ivsell` live = naked BUY 25Δ when IV pct ≥ 0.75 (`run_signal.py §9b`)
    — i.e. it **buys expensive vol at IV extremes**, the opposite of the VRP
    thesis in its comment. **Never schedule `s4_ivsell` as-is.**
  - True debit/credit spreads exist only in `scripts/sim_replay.py`
    (S2 debit 30Δ/20Δ, S4 short-put credit −30Δ/+10Δ… actually −0.30/−0.20).
- Cron runs only default `s1_control` (+ s5 explore inside). s2/s4 are never
  scheduled.

## Bug found & fixed 2026-12-13: monitor identity clobber (EOD flatten dead)

`_load_entry_costs` (`position_monitor.py`) overwrote the SUBMITTED entry on
every MONITOR journal row. MONITOR rows carry no `direction`/`expiry` and a
fresh `ts`, so after the first monitor cycle: `direction=None` →
`_eod_flatten_hit` never fires; `opened_at=now` → held always 0d →
`max_hold_days` never fires and hold-time throttles always see <90m.

Evidence: 2026-12-09 CALL `HK.HSI261218C22650000` (s5, entered 14:00 HKT)
was HOLD at the 15:15 HKT slot on both 12-09 and 12-10, held overnight, and
STOPped 12-11 at −79.2% (168→35, −6,650 HKD). EOD closes that did fire were
afternoon entries placed minutes before 15:15 (no MONITOR row yet to clobber).

Fix: preserve `direction`/`opened_at`/`expiry`/`strategy_id` from the prior
row unless the row is a fresh SUBMITTED open. Regression test
`test_load_entry_costs_monitor_rows_do_not_clobber_identity` in
`tests/test_eod_flatten.py`. Full suite: 125 passed. Live on next HKT
monitor cron (working-tree cron, no deploy). Residual fragility: EOD window
is a single monitor slot (15:15–15:30 HKT, */15 cron); a deferred/unfilled
15:15 close (ask=0 → CLOSE_DEFERRED) still carries overnight. Widening
`from_hkt` to 15:00 (two slots) is the cheap follow-up if a miss recurs.

## Journal evidence (monitor CLOSED, qty-1 era, points; ×50 = HKD)

Since 2026-10-20 (PUT+CALL reopened, EOD on): PUT n=11 **+317pts** (+29/trade);
CALL n=16 **−121pts** (−8/trade) — but CALL losses are contaminated by the
identity-clobber bug above (overnight holds the rule was built to prevent).
Since 2026-11-20: CALL 0/5 −245pts. Do not re-block CALL until post-fix
n grows; re-measure at n=50 CALL closes (registry discipline). PUT edge
decayed Nov (+317 since Oct-20 → −38 in last 8) but stays >> CALL.

Signal quality is the binding constraint, not construction: directional
fires hit ~34% next session (Nov doc), final_prob IC negative-to-unstable,
macro is the sole stable carrier. Constructions change the payoff shape;
they do not create edge. S2 debit-spread sim PF 0.11–0.33 (1y, pessimistic)
is WORSE than naked — capped upside + 2× spread cost on a chain with a 60%
spread cap. S4 credit-spread sim PF flips 0.69–3.02 by seed (M2) / 8–11 for
the −0.10/−0.20Δ variant (M3) at n=7–8/yr — real-looking VRP, tiny sample.

## Routing matrix (target design — paper/shadow first)

| IV pctile | Direction / conviction | Construction | Why |
|---|---|---|---|
| < 0.60 | CALL, conf ≥ gate | BUY CALL naked, 30–45 DTE pref. (not 4–11 weekly), **EOD-flatten same day** | Cheap vol; weekly theta is the killer; overnight gaps are CALL poison (4/4 Oct STOPs) |
| < 0.60 | PUT, conf ≥ gate | BUY PUT naked, overnight allowed | Gaps are PUT tailwind (+204/+75 multi-day winners) |
| 0.60–0.75 | Directional | BUY debit vertical (30Δ/20Δ, 30–45 DTE) | Debit −40–60%, defined risk, theta/vega damped; survives IV crush that kills naked longs |
| ≥ 0.75 | No/weak direction | SELL credit put spread (short −20Δ / long −10Δ…, 30–45 DTE), half-size tiers | Harvest VRP; edge needs no direction accuracy; **defined risk only — never naked short** |
| ≥ 0.75 | Strong direction | Credit spread in direction, or stand down | Buying here pays IV-crush; existing iv_gate blocks buys ≥0.75 — keep |
| any | HOLD / no edge | Nothing (s5 explore PUT-only learning fills stay) | Debit/credit spreads on no-edge = donation with extra steps |

Never: naked short CALL/PUT (unlimited risk/margin); buying 4–11 DTE
weeklies as default (max-theta zone, <2d holds only); straddles (two
premiums vs ~34–46% directional accuracy); scheduling live `s4_ivsell`
until it actually sells.

## Phase 2 (not built 2026-12-13 — needs a decision)

Live spreads require: multi-leg `TradeIdea`, non-atomic 2-leg execution on
an illiquid chain (leg risk), spread-aware monitor exits (close both legs
at % of max profit / credit, not premium-% stops), journal/dashboard
per-spread attribution. That is a redesign, and sim evidence does not yet
justify it (S2 negative, S4 n=7–8). Cheapest honest path:

1. **Shadow-log spreads** in sim_replay/shadow lane: log would-be debit /
   credit spreads at each signal, settle synthetically; promote to a paper
   sleeve only at PF>1.3 all seeds AND n≥24 (M4 bar), 20-trade paper window
   per [[sleeve-registry]] kill rules.
2. If promoted: build multi-leg path behind a sleeve flag, SIMULATE only,
   qty 1, defined-risk sizing (max loss = width − credit).
3. Stop-on-underlying (−0.7× expected move / −1.5× ATR) instead of
   premium-% for any naked remnants.

Rollback for the 2026-12-13 fix: revert the `prior`-merge in
`_load_entry_costs` (one hunk); replayed journal identity is identical
pre/post except direction/opened_at now survive MONITOR rows.

## Follow-up shipped same day (2026-12-13): EOD two-slot window + shadow runner

- `eod_flatten_calls.from_hkt` 15:15 → **15:00** (settings.yaml): monitor slots
  15:00 + 15:15 inside the liquid session, so a deferred/unfilled first slot
  retries instead of carrying overnight. Entry cutoff stays 15:00.
  Test: `test_eod_two_slot_window_from_1500`.
- `scripts/shadow_spreads.py` (read-only wrapper over
  `sim_replay.run_simulation`, no_s1, pessimistic, IV proxy) + pure verdict
  core `tests/test_shadow_spreads.py`. Appends one row/run to
  `data/shadow/spread_shadow_log.jsonl`; summary at
  `/tmp/opencode/hsi_shadow_spreads.json`. Re-run monthly.
- **First run (trailing 1y 2025-12-11→2026-12-11, seeds 42/43/44):**
  - s2 debit: n=13–15, PF 0.19–0.29, net −595…−1,034pts → shadow_continue
    (n<24; directionally failing — do not build live).
  - s4 credit (−0.10/−0.20Δ M3 legs): n=8–10, PF 0.70–0.90, net −46…−143pts,
    WR 67–75% → shadow_continue. **M3's PF 8–11 did NOT replicate on this
    window** — the 3×-credit stop makes losses outweigh frequent small wins.
    Live premium-selling today would bleed slowly; shadow-only stands.

Next shadow rerun due ~2027-01-13 (monthly). Promotion still needs
PF>1.3 all seeds + n≥24 + net>0.

## 2026-12-13 continuation: monthly cron + signal audit + recombine A/B

- Monthly shadow rerun scheduled via ai-manager: job `cron_ybby2bmtmxlwpzrt`,
  shell `0 9 13 * *` ET in the hsi dir (`.venv/bin/python
  scripts/shadow_spreads.py`); manual run verified exit 0 (~5s).
- `scripts/signal_audit.py` (2,062 per-run rows / 77 days, v07x+ era):
  final_prob sd 0.0253. **No duplicate pairs** (max |r|=0.34 intermarket–ta)
  — the Oct "drop >0.8 pairs" hypothesis is dead. Cancelation is structural
  mean offsets: model mean **0.631** vs TA mean **0.299**. Dead weight:
  volatility sd 0.016 (weight 0.10), intermarket 62% pinned at 0.5, flow 42%
  pinned; econ_events sd=0 but already gate-only (not in blend weights).
  Extreme-value next-day hits (first/day): futures 0.60 (n=25), intraday
  0.53 (n=51), TA 0.51 (n=53), model 0.48 (n=56).
- `scripts/signal_recombine_ab.py` (73 labeled days): journal final sd
  0.0243 / fired 13 / hit 0.538 / Brier 0.2520; weighted-mean 0.0353 / 28 /
  0.643 / 0.2481; log-odds 0.0374 / 32 / 0.594 / 0.2486; **log-odds+expanding
  de-bias 0.0381 / 31 / 0.613 / 0.2475**. De-bias widens dispersion and
  doubles fired days with marginally better Brier — direction supported,
  n=73 far too small to wire. Next evidence step if pursued: combine-variant
  A/B in full_backtest (decision replay), not journal post-processing.

## 2026-12-13 continuation 2: full_backtest combine A/B — de-bias REJECTED

`decision.py` gained a default-off `logodds_debias` mode +
`expanding_logit_biases()`; `full_backtest.py` gained `--combine
{weighted,relative,logodds_debias}` with point-in-time bias history
(`tests/test_decision_combine.py`, live path verified unchanged).
1y + conviction gate, 252 days, models snapshotted/restored around runs
(backtest retrain DID overwrite `hsi_model.metrics.json`: 87422309… →
restored):

| combine | signals | trades | hit | Sharpe | PF |
|---|---|---|---|---|---|
| weighted (legacy backtest) | 142 | 28 | 64.3% | 2.43 | 1.71 |
| relative (live mode) | 93 | 23 | 65.2% | **2.95** | **1.80** |
| logodds_debias | 139 | 27 | **48.1%** | 0.25 | 1.06 |

**Verdict: do not wire de-bias.** The journal post-processing A/B (73d,
10 signals, next-day-close label) flattered it; decision replay (6-factor
subset — backtest has no futures/intraday, USDCNH fetch returned 1 row)
shows hit rate collapses to coin-flip. Plausible mechanism: the model/TA
"offsets" partially carry real regime information; centering them away
removes edge. Relative mode beating weighted corroborates the current
live v07y choice. Caveats: single 1y window, n=23–28 trades, directional-
return proxy (LEVERAGE 50) not option fills, no EWM smoothing in any
variant. Mode stays in code default-off as a tested dead end; revert =
delete branch (no live caller passes biases).

## 2026-12-13 continuation 3: trade audit — spike veto rejected, STOP tail quantified

`scripts/trade_audit.py` (57 FIFO-paired fills, 3 unmatched/expired):
- **IV-spike veto REJECTED.** All-era: post-spike (0–2d after IV≥0.25)
  avg −55pts vs clean −20pts. But s5-only sensitivity (qty-1 era):
  post-spike PUT **+31/trade = clean PUT +32**; CALL bad in both buckets
  (−33 vs −25). The all-era effect was legacy qty-5 PUT disasters +
  era confounding. Do not wire the veto.
- **STOP slippage tail is severe:** 19 CLOSE_STOPs with trigger-relative
  fills: mean −16.5pp past trigger, median −16.8pp, worst −58.7pp,
  7/19 beyond −20pp. A −25% premium stop typically fills ≈ −42%.
  Strengthens the stop-on-underlying candidate (backtest already exits
  on underlying returns via LEVERAGE conversion — live/backtest exit
  divergence). Next evidence step: shadow-log underlying-stop triggers
  in monitor cycles before changing live exits.
- **Regime filter verified alive, not dead:** weights.model = 0.14 on all
  2,062 rows because trailing IC stayed ≥ −0.05 since 2026-11-14
  (direct call: 484 usable pairs, IC **+0.449**, scale 1.0 correct;
  zero `regime_filter_failed` log lines). No action.

## 2026-12-13 continuation 4: underlying-stop A/B — 0.7×ATR candidate, 1.5× dead

`scripts/underlying_stop_ab.py`: daily-bar trigger simulation on 37 scored
paired fills (20 skipped: no ATR/entry alignment), BS-repriced exits at
trigger bar. Sensitivity over ATR multiplier:

| mult | stops fired /15 | est Δ vs actual (fired) | winners false-fired /15 |
|---|---|---|---|
| 0.7×ATR14 | 5 | **+26.7pts avg** | 0 |
| 1.0×ATR14 | 2 | +8.2pts | 0 |
| 1.5×ATR14 | 1 | −22.7pts (n=1) | 0 |

Mechanism: premium stops mostly fire on theta/vol crush, not spot —
1.5×ATR (Oct candidate) almost never triggers before the premium stop.
0.7×ATR14 fires earlier on true adverse moves with zero daily-close false
triggers on winners, but n=5 fired, BS-estimated (not filled) exits, and
daily-close triggers understate intraday false-fire risk. **Verdict:
shadow-log candidate only** — add intraday spot (`client.hsi_snapshot()`
exists) trigger logging to monitor cycles, compare vs premium-stop fills
live, revisit at n≥20 fired. Not wired live.

## 2026-12-13 continuation 5: MiroFish gate audit — insufficient evidence (n=2)

`scripts/mirofish_gate_audit.py` (first-fired-per-day, since 2026-11-26):
303 decision rows → blocked 90 (30%), neutral 185, uninstrumented 28,
**applied-without-block 0** — with every sleeve at qty 1, the 0.5 shrink
always rounds below one contract, so the gate is binary block/allow today.
All 26 fired rows are CALLs on just **2 dates** (12-08, 12-10); both days'
next-day direction was down (blocked day hit 0.0, neutral day hit 0.0,
|move| 0.49% vs 0.94%). **Verdict: INSUFFICIENT EVIDENCE** — neither
promote nor demote; gate stays paper-only as-is. The shrink path becomes
meaningful again only if s1 qty cap lifts (n=50 rule). Rerun monthly with
shadow_spreads; fired-day count is the metric to watch.

## 2026-12-13 continuation 6: underlying-stop shadow logging wired (journal-only)

`position_monitor.py`: per-cycle spot (`hsi_snapshot`, failures degrade to
no-shadow that cycle) + ATR14 from local parquet; entry spot/ATR set once
in per-code state on first cycle seen (monitor runs */15, so normally
minutes after entry); `shadow_spot/entry_spot/adverse_pts/atr/stop_hit`
journaled on MONITOR rows. **Never consulted by exit logic** — actions
verified unchanged in tests (adverse −400pts → `shadow_stop_hit=true`,
action still HOLD). Config `strategy.underlying_stop_shadow {enabled:true,
atr_mult:0.7}` kill switch. Tests `test_underlying_stop_shadow.py` (5);
full suite 151 passed. Evidence review point: n≥20 fired shadow triggers
with paired actual outcomes (~monthly with s5 flow).

Watcher design smell (found 2026-12-14, not changed): `watch_explore.py`
step-up condition (s1 drought + low s5 fill rate) is permanently true while
s1 starves, so budget pins at max 3/day through any above-floor bleed —
only brake is LOSS_FLOOR_HKD −20,000 over the window (s5 trailing net
−8,800 HKD at check). Candidate guard: step up only if window s5_net ≥ 0.
Left as operator policy decision (Oct learning-budget design intent);
watcher cron itself is healthy (daily HOLD logs, writes only on change).

Monthly evidence chain (2026-12-14): ai-manager job `cron_ybby2bmtmxlwpzrt`
command now chains shadow_spreads + mirofish_gate_audit + trade_audit
(PATCH-verified, manual run exit 0 ~7s). Shadow journal rows start
accumulating from the 2026-12-14 HKT session (wired 12-13, book flat).
