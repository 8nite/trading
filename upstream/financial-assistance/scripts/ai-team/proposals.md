# AI Team Proposals — structural oddities → tracked change requests

Rule (see `registry.md` §proposals): a structural oddity in inputs (all candidates
in one bucket, a whole source class failing, a category never appearing) gets an
entry here with evidence — never just a symptom log line. The deep retro
(`DEEP-RETRO.md`) endorses or rejects; only `endorsed` entries become approvals/fixes.

Entry format:

```markdown
## YYYY-MM-DD — <ask>

Evidence: <numbers showing the skew: counts, windows, sources>
Proposed change: <concrete edit, file + values>
Status: open|endorsed|actioned|rejected
```

## 2026-11-30 — main signal pass cannot finish 30 candidates when many score BUY (2nd straight exit-124 kill)

Evidence: 11-27 run 180103 killed at 16/30 (timeout 124, session partial);
11-30 run 20261130-180106-6588abfa killed 13:10:54 at ~9/30 with DIOD debate in
flight (9 engine BUYs: EZPW/EXLS/GRMN/BCPC/CTSH/AMAT/CTAS/ADUS/DIOD, 8 debated
~60-90s each via 3-4 opencode LLM calls per debate). Every engine BUY triggers a
full 5-persona debate, so high-BUY days structurally exceed the [pre-signals]
time budget; veto unanimity (zero BUY votes across 8 debates both days) means
the spent debate time bought no executable output either.
Proposed change: TBD by deep retro — options: (a) raise [pre-signals] timeout in
trading-cron.sh, (b) cap debates per pass (score-ranked, defer rest with
explicit reason), (c) pre-filter sub-0.50 finals from debate on high-BUY days.
No config touched by this brief.
Status: open

## 2026-10-02 — correct HSI no-trade band docs to [0.47, 0.53]

Evidence: `registry.md` §hsi stated band [0.45, 0.55], but deployed HSI settings
use `signal_threshold` 0.53, i.e. effective no-trade band [0.47, 0.53]. Doc/code
mismatch confirmed by direct comparison.
Proposed change: fix both band numbers in `registry.md` §hsi to [0.47, 0.53].
Status: actioned

## 2026-10-14 — raise/split the EOD sleeve-refresh time budget (6 straight exit-124 timeouts)

Evidence: `fundmanager-cron.log` shows `[eod] Sleeve engine exited 124` on 10-07, 10-08,
10-09, 10-12, 10-13, and 10-14 — every EOD run in the window. Today's run processed
IDR→RMD alphabetically then was killed at 16:34:26 (~4 min budget) before finishing the
universe; the chained equity-snapshot step also died exit-124 today (no EOD
`risk_snapshots` row; 10-13 snapshot succeeded). Attribution *reads* are unaffected
(they run before the engine), so the dashboard stays green while the refresh never lands.
Proposed change: raise the EOD sleeve timeout (or split: holdings re-tag first,
candidate refresh deferred to morning) and decouple the equity-snapshot step from the
sleeve-engine exit code so one timeout cannot kill both.
Status: open

## 2026-10-21 — main-phase entry gate starved evaluation on macro-UNKNOWN (FRED 0/8 → 26/32 entry_blocked)

Evidence: main run `20261021-170042-aff84d98` (`run_logs` status=`partial`,
issues=`[candidate_refresh_failed, market_context_unavailable]`):
`fm_funnel` 32 rows = {entry_blocked/market_context_unavailable: 26,
sell_cooldown: 3, below_threshold: 1 (INGR 0.1674), missing_fundamentals: 1 (NFG),
holding_no_rebuy: 1 (UTHR 0.3841 BUY-print held)} — 81% of candidates in one
bucket, first main-phase occurrence (10-20: 0 entry_blocked; reasons spread over
8 categories). Cause: FRED fetch failed 8/8 series (`Expecting value: line 1
column 1 (char 0)` — non-JSON/HTTP-error response) → `macro_regime=UNKNOWN` →
`engine.py:1041-1044` sets `entry_block=market_context_unavailable` →
`engine.py:1272-1273` records every non-held candidate `entry_blocked` without
scoring, and `engine.py:1102,1123` reports core-sleeve + hedge passes `blocked`.
Only 2 candidates actually scored (INGR, UTHR) vs ~21 on 10-20, so signals=0 is
starvation-by-gate, not selectivity. Cross-asset feed was healthy (12/12,
risk=NEUTRAL) — a whole single-source class (FRED macro) failing now vetoes the
entire entry book.
Proposed change: TBD by deep retro — candidates: (a) degrade to cross-asset-only
context (skip the entry block when cross_asset 12/12 healthy and only FRED is
down), (b) keep the block but cap its blast radius (e.g. evaluate top-N anyway
and flag `macro_unknown` on resulting signals instead of blocking), or
(c) cache last-known-good macro regime (24h FRED cache already exists — use
stale-cache with `macro_stale` flag rather than UNKNOWN). Any edit needs
walk-forward evidence per §evidence; no code touched by this brief.
Status: open

## 2026-11-03 — HSI control direction skew: 28/28 CALL-lean, all conviction-gated (2nd straight session)

Evidence: journal `memory/trades/` decision direction split drifted 10-30:
28 HOLD / 0 CALL → 11-02: 14 HOLD / 14 CALL → 11-03: 0 HOLD / 28 CALL
(all 28 trade_blocked=false, final_prob 0.5342–0.5708 avg 0.5498, conf
0.058–0.120 vs 0.150 gate → 28 `skip/CONVICTION_LOW`, 0 submitted, 0 fills).
All candidates in one directional bucket two sessions running; third session
of CALL-lean drift. Underlying: model prob pinned high (~0.667–0.674) while
ta stayed bearish (0.23–0.43); macro/fundamental/flow static all day
(0.62/0.63/0.62 every run); agreement `weak` on all 28 runs. Gate worked
(no fills, book flat, net 0) — this is a skew watch, not a loss event.
Proposed change: TBD by deep retro — candidates: (a) confirm regime-driven
(rally tape: futures gap +0.447%, session ret +0.0024) and take no action,
(b) review model-signal dominance under `combine_mode: relative` if a 3rd
CALL-lean session prints, (c) revisit conviction-gate calibration only with
walk-forward evidence per §evidence. No config touched by this brief.
Status: open

## 2026-11-04 — HSI control direction skew, 3rd straight session: first fire since 10-16, EOD-flattened +115 HKD (follow-up to 2026-11-03 entry, Status: open)

Evidence: journal `memory/trades/trades-2026-11-04.jsonl`: 28/28 decisions
direction CALL (final_prob 0.5307–0.6083, avg 0.573; conf 0.046–0.206, avg
0.127 vs 0.150 gate). Conviction gate passed once — 06:00 UTC run (conf
0.177, final_prob 0.5986) submitted `trade` CALL HK.HSI261113C24000000 x5 @
ask 168 (order 8544895, rationale `[forced]`, zero slippage vs ask). Monitor
path: -4.8% → -8.3% → +6.0% → +15.5% peak → EOD-flatten CLOSE at bid 191
(order 8545500, +13.7%, realized +115.0 HKD broker-confirmed 07:30 UTC).
Remaining 27 slots skipped: CONVICTION_LOW x13, EXPIRY_CONC x4 (position
open), REENTRY_COOLDOWN x7 (post-close), TIME_WINDOW x2, NO_LIQUID_OPTION x1.
Agreement split 14 weak / 14 majority (first non-unanimous-weak session of
the streak); ta recovered intraday (0.43→0.61) while model stayed pinned
~0.66. Book flat into the close (open 0, dashboard agrees).
Proposed change: unchanged from 11-03 — TBD by deep retro; `hsi.band-nudge`
still gated (3 degenerate sessions < 5 minimum, no backtest evidence). The
fire-then-flatten path worked exactly as designed (gate selected the single
highest-conviction run; EOD rule banked the gain and avoided overnight gap).
No config touched by this brief.
Status: open

## 2026-11-05 — HSI control direction skew, 4th straight session: 2nd conversion, trailing-stop close +90 HKD (follow-up to 2026-11-03 entry, Status: open)

Evidence: journal `memory/trades/trades-2026-11-05.jsonl`: 28/28 decisions
direction CALL (final_prob 0.6041–0.6238, avg 0.6142 — strongest of the
streak; conf 0.198–0.235, all above gate, zero CONVICTION_LOW skips).
02:00 UTC run submitted `trade` CALL HK.HSI261113C24800000 x5 @ ask 203
(order 8549722, rationale `[forced]`); monitor path: -2.5% → +10.8% →
+20.7% → +37.4% peak → lunch CLOSE-deferrals x4 (session gate + one
one-sided ask=0 quote, transient) → trailing-stop CLOSE_TRAIL 05:00 UTC
(+8.9%, order 8550591) → broker-confirmed CLOSED 05:15 UTC, realized +90.0
HKD exact ((221-203)x5), pnl-cron independently confirms
(closed=1, realized=90, net=90, open_n=0). Remaining 27 slots skipped:
EXPIRY_CONC x3, TIME_WINDOW x4 (11:00–11:45 HKT midday block), IV-gate
(OTHER) x3 (iv_pct 0.79 at lunch), NO_LIQUID_OPTION x1, REENTRY_COOLDOWN
x16 (post-close). Agreement `majority` on all 28 runs (first unanimous
session of the streak); ta flipped decisively bullish (0.607–0.788, avg
0.708) while model stayed pinned ~0.645. Book flat after 13:15 HKT
(open 0, dashboard agrees).
Proposed change: unchanged from 11-03/11-04 — TBD by deep retro;
`hsi.band-nudge` still gated (3 degenerate 28/28 sessions < 5 minimum —
11-02 was 50/50, not degenerate — and no backtest evidence). Two
conversions now banked (+115, +90); skew watch continues. No config
touched by this brief.
Status: open

## 2026-11-06 — HSI control direction skew, 5th straight CALL-lean / 4th straight 28/28 session: all 28 IV-gated, zero fills, book flat (follow-up to 2026-11-03 entry, Status: open)

Evidence: journal `memory/trades/trades-2026-11-06.jsonl`: 56 rows (28
decision + 28 skip, counted via /usr/bin/python3). 28/28 decisions direction
CALL (final_prob 0.5520–0.6027, avg 0.5660; raw 0.5479–0.5925), all
trade_blocked=False, agreement `majority` x28. All 28 paired skips
reason_code OTHER = IV gate (iv_pct 0.77–1.00, avg_iv 24.2–27.5%;
iv_spike_detected x16 in hsi.log: "IV crush risk — avoid buying options").
Zero `trade`, zero `monitor`, zero fills; pnl-cron confirms
(closed=0, open_n=0, realized=0, net=0); dashboard hsi agrees
(open_positions 0, fired-signals-filled pass). Conviction simultaneously
collapsed: conf 0.0936–0.1849 (mean 0.1188), 23/28 below the 0.150 gate
(vs 11-05 all above gate) — IV gate fires first in the pipeline so the
recorded block reason is IV on all 28, but either gate blocks; outcome
identical. Event context: US Non-Farm Payrolls tonight 20:30 HKT flagged
critical in the econ calendar — event-driven IV extreme is the plausible
cause, gate working as designed.
Proposed change: unchanged from 11-03/11-04/11-05 — TBD by deep retro;
`hsi.band-nudge` still gated (4 degenerate 28/28 sessions < 5 minimum —
11-02 was 50/50, not degenerate — and no backtest evidence). Skew watch
continues; if a 5th 28/28 session prints, the session-count minimum is met
but backtest evidence is still required before any band change. No config
touched by this brief.
Status: open
