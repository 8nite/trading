# Strategy Progress Board

Use this file as the live progress board for the current optimization task.
It can be updated automatically by `scripts/run-and-log-backtest.mjs` and `scripts/log-backtest-run.mjs`.

Rules:

- Keep one row per candidate.
- Do not delete dropped candidates. Mark them `Dropped` and state why.
- **Memorize Results**: When a testing run is completed, generate a Markdown report and save it to the Obsidian vault under `memory/backtest/<instrument>/<run_or_candidate>.md`.
- Update `Last Run ID`, `Last Result`, and `Next Action` after every meaningful backtest.
- Keep the "Best So Far" table in sync with `backtest-ledger.csv`.

## Progress Board

| Item | Candidate ID | Status | Current Gate | Last Run ID | Last Result | Next Action | Notes |
|---|---|---|---|---|---|---|---|
| Baseline copy | [[btc-2026-04-07-a]] | Blocked | 1 week | `run-002` | PF=0.64, Net=-220.15, N=2 | inspect executed trades and debug output before more tuning | strong on Nov 1-7, fails adjacent Nov 8-15 week |
| Momentum-regime variant | [[btc-2026-04-07-b]] | Dropped | 1 week | `run-003` | PF=0.64, Net=-220.15, N=2 | keep as archived reference only | 7-day momentum filter produced no improvement |
| 1-day momentum filter | [[btc-2026-04-07-c]] | Dropped | 1 week | `run-005` | N=0 | do not continue | blocks both weak and strong week completely |
| Body-confirm filter | [[btc-2026-04-07-d]] | Dropped | 1 week | `run-006` | PF=0.64, Net=-220.15, N=2 | do not continue | no effect versus baseline on weak week |
| Higher Min Breakout | [[btc-2026-04-07-e]] | Dropped | 1 week | `run-007` | PF=0.00, Net=-619.49, N=1 | do not continue | fewer trades but worse PnL |
| Tighter entry-gap filter | [[btc-2026-04-07-f]] | Dropped | 1 month research | `run-021` | PF=0.26, Net=-1956.94, N=7 | keep as unstable-reference only | 2.0x entry-gap is much better than baseline in Jan 2026 (`run-020`) but materially worse than 2.5x in Nov 2025, so the parameter region is not stable |
| Entry-gap 2.5x | [[btc-2026-04-07-g]] | Blocked | 1 month research | `run-019` | PF=0.41, Net=-1102.20, N=6 | pause expansion; keep as best short-window candidate while researching a new filter family | best result so far on the 2-week gate, but still negative in both Nov 2025 month (`run-013`) and Jan 2026 month (`run-019`) |
| Entry-gap 2.5x + shorts on | [[btc-2026-04-08-h]] | Dropped | 1 month | `run-015` | PF=0.48, Net=-3870.48, N=24 | do not continue | short side made the November repair materially worse; `run-014` before parser fix is invalid for comparison |
| Entry-gap 2.5x + trend bias | [[btc-2026-04-08-i]] | Dropped | 1 month | `run-016` | PF=0.00, Net=-532.22, N=1 | do not continue | trend bias blocked almost all trades and still lost money |
| Entry-gap 2.5x + false-breakout exit | [[btc-2026-04-08-j]] | Dropped | 1 month | `run-017` | PF=0.62, Net=-1257.70, N=12 | stop same-window tuning; switch to deeper research or a different validation slice | false-breakout exit cut winners more than losers on the failed month |
| Fast trend bias 500/0 | [[btc-2026-04-08-k]] | Research only | cross-month month check | `run-023` | Nov PF=2.46, Net=760.35, N=4; Jan N=0 | do not promote; over-restrictive outside Nov 2025 | first month-level positive repair on November, but it shuts the strategy off in January |
| Fast trend bias 500/20 | [[btc-2026-04-08-l]] | Dropped | 1 month research | `run-024` | N=0 | do not continue | adding a neutral band did not restore January trades |
| Fast trend bias 200/20 | [[btc-2026-04-08-m]] | Dropped | 1 month research | `run-025` | PF=0.00, Net=-454.01, N=1 | do not continue | shorter lookback restored one January trade, but it was still a loser |
| Breakout-quality combo | [[btc-2026-04-08-n]] | Stalled | confirmation (2wk Apr 1-14) | `run-052` | PF=0.94, Net=-216.20, N=15 | stalled after 3 confirmation gate failures; revisit when new shock data available | exploratory shock week (Apr 7-13) passed PF=1.28 N=10 but full 2-week Apr 1-14 fails; 3 param repairs all failed |
| Apr 2025 shock baseline | [[btc-2026-04-14-a]] | Stalled | confirmation | `run-052` | exploratory PASS PF=1.28; confirmation FAIL PF=0.94 after 3 repairs | advance to USDINDEX; BTCUSD stalled | pre-shock Apr 1-6 drags 2-week PF below 1.0; MinBreak/MinConsol/ConfirmBars all fail to fix |
| USDINDEX shock baseline | [[dx-2026-04-14-a]] | Stalled | confirmation | `run-057` | exploratory PASS N=3 PF=∞; confirmation FAIL N=4 (min=5) despite PF=5.16 | advance to US50; USDINDEX stalled | N stuck at 4 in 2wk window; MinConsolBars=1 floods trades (PF→0.94); MinTP/MinZoneStrength inert |
| US50 Apr 2025 baseline | [[us50-2026-04-14-a]] | Stalled | expansion4 (1yr) | `run-062` | exploratory PASS N=13 PF=3.70 → confirmation/exp1/exp3 all PASS N=15 PF=3.41 → 1yr FAIL N=2 | superseded by context-stable repair candidate `us50-2026-04-16-b` | CRITICAL finding remains valid: 6mo (Apr-Sep) N=15 vs 1yr (Mar-Apr) N=2 when LB=500; March context suppresses Apr signals |
| Expansion 2 (6-month) validation for i_min_consol=3 | [[xau-2026-04-09-c]] | INVALID | — | `run-040` | INVALID — runs 037-039 were copy-pasted data | do not promote; actual 6mo result is N=8 PF=1.32 | runs 037-039 have identical N=48 PF=1.90 across 3 different windows — impossible; invalidated |
| Stage 1-Expansion confirm_bars=3 | [[xau-2026-04-09-d]] | Promoted | Full year | `run-047` | PF=2.21, Net=+57.43, N=12 (1yr) | deployed confirm_bars=3 to production Pine | key fix: confirm_bars=3 achieves 100% WR on shock week; PF=2.21 over 1yr; regime-concentrated but profitable |
| US50 context-stable LB200 | [[us50-2026-04-16-b]] | Promoted | Full year | `run-065` | PF=1.05, Net=10.14, N=13, DD=0.00% | deployed to signal-api/strategy/USA500_v2026-04-16-context-stable.pine | improvement attempts (MinBreak=0.14/0.15, shorts-only) all fail N gate (N=8, N=5); original params best viable |
| US50 MinBreak=0.14% repair | [[us50-2026-04-17-break015]] | Dropped | expansion4 | `run-071` | PF=1.37, Net=43.06, N=8, DD=0.00% | do not continue; gate fail (N<10) | 0.14% and 0.15% both yield same N=8; removes loss-cluster longs but insufficient trade count |
| US50 shorts-only repair | [[us50-2026-04-17-shortsonly]] | Dropped | expansion4 | `run-072` | PF=1.94, Net=55.78, N=5, DD=0.00% | do not continue; gate fail (N<10) | SHORT side strong (WR=60%, PF=1.94) but only 5 trades in 1yr; shock-event strategy inherently low-freq |
| WTI phase2 baseline | [[wti-2026-04-16-a]] | In progress | stage1 | `run-066` | PF=0.56, Net=-17.88, N=170, DD=0.00% | run one-filter-at-a-time repair loop to improve PF | local WTI dataset currently spans Apr 2026 only; window reflects available data |
| WTI retest long-only | [[wti-2026-04-16-b]] | Research only | stage2 | `run-067` | PF=0.88, Net=-0.85, N=34, DD=0.00% | hold as best WTI branch; continue calibration when longer WTI history is available | best current WTI branch on available Apr-2026 dataset; near break-even |
| XAUUSD Loop2 short test | [[xau-loop2-short-test]] | Closed | exploratory | `run-068` | LONG N=5 WR=100% PF=∞ / SHORT N=4 WR=25% PF=0.38 | XAUUSD stays longs-only; shorts confirmed bad | Shock week confirms fundamental uptrend; SHORT side loses -30.18 vs LONG +53.70 |
| BTCUSD Loop2 fresh 2wk (Apr 7-20) | [[btc-loop2-fresh2wk]] | Stalled | confirmation | `run-070` | N=12 PF=0.88; MinConsol=3 repair N=2 PF=0.00 | BTCUSD remains stalled; no viable 2wk window found | Post-shock Apr 14-20 drags result same as pre-shock Apr 1-6; BTC edge limited to shock week only |
| promote LB=200→100 (XAUUSD shock week log) | [[xau-lb100-2026-04-21]] | In progress | 1 week | `run-087` | PF=0.47, Net=-49.13, N=11, DD=0.08% | expand to 6wk | LB=100 promoted 2026-04-21; +65% annual trades vs LB=200 |
| SPX500 MinBreak 0.12%→0.08% | [[us50-cycle11-mb008]] | Dropped | 1 week | `run-088` | PF=0.72, Net=-83.22, N=17 | Improvement sweep closed | Lower MB reduces PF; no improvement path |
| SPX500 MinBreak 0.12%→0.06% | [[us50-cycle11-mb006]] | Dropped | 1 week | `run-089` | PF=0.84, Net=-44.88, N=18 | Improvement sweep closed | Still below PF=1.0 |
| SPX500 MinBreak 0.12%→0.04% | [[us50-cycle11-mb004]] | Dropped | 1 week | `run-090` | PF=0.71, Net=-99.07, N=19 | Improvement sweep closed | Lowest MB; worst PF |
| SPX500 MinRR 1.5→1.0 | [[us50-cycle11-rr10]] | Dropped | 1 week | `run-091` | PF=0.10, Net=-221.34, N=8 | Improvement sweep closed | Closer TP = worse results |
| SPX500 MinRR 1.5→2.0 | [[us50-cycle11-rr20]] | Dropped | 1 week | `run-092` | PF=0.32, Net=-253.68, N=18 | Improvement sweep closed | Farther TP = worse results |
| SPX500 MinZoneStrength 20→15 | [[us50-cycle11-mz15]] | Dropped | 1 week | `run-093` | PF=1.05, Net=10.14, N=13 | Improvement sweep closed | Same as baseline; no improvement |
| SPX500 MinZoneStrength 20→30 | [[us50-cycle11-mz30]] | Dropped | 1 week | `run-094` | PF=0.96, Net=-8.11, N=14 | Improvement sweep closed | Fewer trades, lower PF |
| SPX500 shorts-only | [[us50-cycle11-shortsonly]] | Dropped | 1 week | `run-095` | PF=1.17, Net=21.28, N=8 | Gate fail (N<10) | Shorts strong but too few trades |
| SPX500 shorts-only 1yr | [[us50-cycle11-shortsonly-1yr]] | Dropped | 1 year | `run-096` | PF=1.17, Net=21.28, N=8 | Gate fail (N<10) | Short edge doesn't expand beyond shock week |
| SPX500 shorts-only MB=0.04% 1yr | [[us50-cycle12-short-mb004]] | Dropped | 1 year | `run-098` | PF=0.87, Net=-31.56, N=14 | Gate fail (PF<1.0) | Lower MB adds losing trades |
| USDINDEX H1 (BTC pattern) | [[usdindex-2026-06-27-h1]] | Validated | Phase 5 done | manual sweeps 2026-06-27 | PF=1.20, Net=+2.16, N=60, WR=55% (full year 2025-04→2026-04) | deploy decision: user approval | adapted from BTC H1 breakthrough (CB=3, LB=100, AP=30%); MB=0.05, TP=0.30%, SL=20tk, RR=1.5, SHORT-only; OOS PF=1.55 (no overfit); 4 of 5 quarters profitable; pattern same as [[btcusd-config-regression-fix-2026-06-25]] |
| WTI stops recalibration | [[wti-2026-07-04-recalib]] | **Promoted+Deployed** | live verify pending | run-102→run-108 | 3mo PF=1.06 N=127; OOS PF=1.12 N=48; 2wk PF=1.20 | watch next 1-2 weeks for PF≥1.0 live | **Single fix: i_min_sl 12→60** (was sole cause of 6/29-7/3 bad week, WR 16.7%); min_break=0.15 tested but rejected (regime-locked, OOS PF 0.83); deployed 2026-07-04 12:05Z |
| bar-gap-fill | [[xauusd-bargap-fill]] | In progress | 1mo | `bargap-xauusd-1mo-post` | PF=1.17, Net=33.72, N=15, DD=0.05% |  | VAL-MT4-010/011 bar-gap-fill post-fix 1mo; compare vs pre-fix /tmp/bargap-prefix-xauusd-1mo.txt |
| bar-gap-fill | [[wti-bargap-fill]] | In progress | 1wk-shock | `bargap-wti-1wkshock-post` | PF=4.17, Net=6.62, N=10, DD=0.00% |  | VAL-MT4-011 second gap-free window; compare vs /tmp/bargap-prefix-wti-1wk.txt |
| bar-gap-fill | [[spx500-bargap-fill]] | In progress | 1mo | `bargap-usa500-1mo-post` | PF=0.54, Net=-2038.10, N=437, DD=2.09% |  | VAL-MT4-010/011 bar-gap-fill post-fix 1mo; compare vs pre-fix /tmp/bargap-prefix-usa500-1mo.txt |
| bar-gap-fill | [[btcusd-bargap-fill]] | In progress | 1wk-shock-h1 | `bargap-btcusd-h1-1wkshock-post` | PF=0.74, Net=-2871.06, N=16, DD=4.02% |  | VAL-MT4-011 second gap-free window; compare vs /tmp/bargap-prefix-btcusd-h1-1wk.txt |
| bar-gap-fill | [[usdindex-bargap-fill]] | In progress | 1mo-h1 | `bargap-usdindex-h1-1mo-post` | PF=1.90, Net=1.62, N=9, DD=0.00% |  | VAL-MT4-010/011 bar-gap-fill post-fix 1mo H1; compare vs pre-fix /tmp/bargap-prefix-usdindex-h1-1mo.txt |

## Best So Far

| Window | Run ID | Candidate ID | PF | Net Profit | Max DD | Notes |
|---|---|---|---|---|---|---|
| 1 week | `run-001` | [[btc-2026-04-07-a]] | 3.68 | 1165.73 | 0.00% | Nov 1-7 bull regime baseline; strong but needs adjacent-week confirmation |
| 2 weeks | `run-012` | [[btc-2026-04-07-g]] | 2.78 | 775.33 |  | still the strongest 2-week result by PF, but newer candidate `n` also stays positive on this gate with lower N |
| 1 month | `run-026` | [[btc-2026-04-08-n]] | 1.47 | 251.30 |  | first month-level positive BTC candidate without relying on trend bias |
| 2 months |  |  |  |  |  |  |
| 6 months | `run-046` | [[xau-2026-04-09-d]] | 1.82 | 47.94 | 0.04% | XAUUSD confirm_bars=3 — all 13 trades in Q2; zero Q3-Q4 |
| 1 year | `run-047` | [[xau-2026-04-09-d]] | 2.21 | 57.43 | 0.02% | XAUUSD full dataset; shock-event concentrated; 12 trades in 1yr |

## Current Blockers

| Date | Blocker | Impact | Action |
|---|---|---|---|
| 2026-04-25 | BTCUSD & DXUSD lack systematic edge across market regimes | S&R breakout only works during shock events; no parameter/filter fixes this | Moved to `dormant_instruments`; manual reactivation only during confirmed high-volatility regimes |
| 2026-04-25 | WTI insufficient historical data | Only 24 days of M1 data available | Continue data collection; evaluate when 2-3 months available |

| XAUUSD Loop 3 short test | [[xau-loop3-minbreak020]] | Closed | exploratory | `run-073` | LONG N=0 SHORT N=1 WR=0% PF=0.000 | XAUUSD stays longs-only; loop 3 short investigation closed | MinBreak=0.20% kills longs too; no asymmetric directional filter possible without Pine code change |
| BTCUSD Loop 3 longs-only | [[btc-loop3-longsonly]] | Stalled | confirmation | `run-074` | N=12 WR=58.3% PF=0.880 (identical to run-069) | BTCUSD stall confirmed for loop 3; BTC script defaults to longs-only | Explicit Trade Longs=true/Shorts=false override makes no difference; default is already longs-only |
| USDINDEX Loop 3 v2026-03-26-initial | [[dx-loop3-2026-04-18-a]] | Stalled | expansion1 | `run-081` | exploratory PASS N=6 PF=3.32 → confirmation PASS N=9 PF=1.32 → expansion1 FAIL N=14 PF=0.644 (3 repairs) → session filter FAIL N=5 PF=0.200 | USDINDEX stalled; all 5 instruments processed; phase=all_done | Session filter 0800-1200 ET collapses N 14→5 and PF 0.644→0.200; shock-week DX trades occur outside London window; shock-week-only edge across all instruments confirmed |
| XAUUSD Loop4 short-dir-filter LB=20 | [[xau-loop4-short-dir-lb20]] | Closed | exploratory | `run-082/084/086` | LONG N=5/11/11 WR=100%/63.6%/63.6% PF=∞/2.11/2.11; SHORT N=0 across all windows/LBs | XAUUSD short investigation closed; longs-only confirmed | Short-dir-filter (LB=20 and LB=5) blocks all shorts in April 2025; gold in fundamental uptrend generates zero qualifying short breakout setups; filter script created at v2026-04-19-short-dir-filter |
| BTCUSD Loop4 LB=100 retry | [[btc-loop4-lb100]] | Stalled | confirmation | `run-083` | N=12 WR=58.3% PF=0.880 (identical to LB=200) | BTCUSD confirmed stalled; no further param changes viable | LB=100 produces same result as LB=200; post-shock drag is structural not parameter-sensitive |
| BTCUSD Loop4 shorts enabled | [[btc-loop4-shorts-enabled]] | Dropped | confirmation | `run-085` | N=26 SHORT WR=14.3% PF=0.380 net=-5339 | BTCUSD stays longs-only; shorts catastrophic | SHORT WR=14.3% PF=0.089 net=-4967; post-shock BTC reversal does not generate clean short breakout signals |

## Current Focus

- **Phase: WTI RECALIBRATION DEPLOYED — 2026-07-04. Single fix `i_min_sl` 12→60.**
- **Deployed:** `signal-api/strategy/WTI_v2026-07-04-stops-fix.pine` (ConfigMap rolled, pod restarted 12:05Z)
- Full details: `memory/backtest/WTI/wti-2026-07-04-recalib.md` | Methodology: `memory/strategy-optimization-methodology.md`

### WTI Recalibration Result (2026-07-04)

| Window | N | WR(S) | PF | Net | MaxDD | Gate |
|---|---|---|---|---|---|---|
| 2026 Q2 in-sample (3mo) | 127 | 24% | 1.06 | +3.66 | 0.01% | PF≥1.0 ✓ N≥30 ✓ |
| 2026 2-week (bad week) | 23 | 30% | 1.20 | +1.78 | — | — |
| 2025-04 OOS ($95 oil) | 48 | 31% | 1.12 | +2.37 | 0.01% | PF≥1.0 ✓ |

### Final Instrument Status (2026-07-04)

| Instrument | TF | Direction | LB | CB | AP | MB% | MinTP% | RR | MinSL(tk) | FB | 1yr PF | Monthly% |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| XAUUSD | M1 | Longs | 200 | 3 | 40 | 0.12 | 0.20 | 2.0 | — | ✓ | 2.31 | 3.81% |
| SPX500 | M1 | Both | 100 | 1 | 40 | 0.12 | 0.60 | 1.5 | — | — | 1.52 | 3.62% |
| BTCUSD | H1 | Both | 100 | 3 | 30 | 0.10 | 0.70 | 1.5 | — | — | 1.24 | 17.4% |
| USDINDEX | H1 | Shorts | 100 | 1 | 30 | 0.05 | 0.10 | 1.5 | — | — | 1.27 | 3.73% |
| WTI | M1 | Shorts | 500 | 2 | 30 | 0.10 | 0.25 | 2.5 | **60** | ✓ | 1.06 | — |

### Signal-API Strategy Files Deployed (2026-07-04)
- `XAUUSD_v2026-05-22-recalibrated.pine` (FB exit enabled)
- `SPX500_v2026-06-08-m1-session-fix.pine` (LB=100, both directions)
- `BTCUSD_v2026-05-28-h1.pine` (H1, LB=100, $10 cash comm)
- `USDINDEX_v2026-06-27-h1.pine` (H1, LB=100, AP=30%, 0.04% comm)
- `WTI_v2026-07-04-stops-fix.pine` (LB=500, RR=2.5, **MinSL=60**, FB exit, 0.04% comm) — NEW

### Key Learnings (2026-05-29 Campaign)
1. **Always test both M1 and H1** — BTCUSD was catastrophic on M1, profitable on H1
2. **Calibrate ActivePct per instrument** — 30% unlocked USDINDEX and WTI
3. **High RR compensates for low WR** — WTI WR=36% but RR=2.5 makes it profitable
4. **FB exit helps** — XAUUSD and WTI both benefited
5. **Check ALL data files** — WTI data was in `US_Light_Crude_Oil`, not `WTI`
6. **M1→H1 aggregation** added to signal-api — no EA changes needed for H1 strategies

### No Current Blockers — All 5 Instruments Active & Deployed

Image: `registry.nexvision.cc/8nite/signal-api:20260528-all-5-instruments`
H1 strategies (BTCUSD, USDINDEX) aggregate M1→H1 automatically.
