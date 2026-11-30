---
title: MT4 profitability fix plan
date_modified: 2026-09-05
tags: [mt4, signal-api, profitability, correctness, sizing, h1, data-quality]
status: active
related: [mt4-signal-fix-2026-08-21, mt4-lot-sizing-and-market-execution-fix-2026-08-20, m4-mt4-promotions-2026-08-27]
---

# MT4 signal profitability — fix plan and checklist

Date: 2026-09-05. Type: plan + execution record. Read-only investigation found stored
history 472 closed trades net −136.66 PF 0.90, last 30d +52.56 fragile on one XAU
winner +286.79, WTI last 30d 25 trades net −77.82 PF 0.29.

Project constraint from `signal-algo-trade/CLAUDE.md`: pure price action, no
RSI/MACD/SMA patches. Fix S&R logic, sizing, data, and parity first. Indicator
family change needs explicit research scope, not silent config change.

## Checklist

### Phase 0 — plan record
- [x] Write this plan file
- [ ] Update `memory/INDEX.md` after significant fix
- [ ] Update LATEST-SUMMARY in signal-algo-trade if durable

### Phase 1 — correctness and capital protection
- [x] 1a. Normalize signal `Action` to OPEN before risk-gate, risk engine, and sizing
- [x] 1b. Verify `suggested_lots` computed on ingest, no 76/76 nil repeat
  - PROVEN LIVE 2026-09-07: `sig_20260907T075500` (engine, WTI) carries
    suggested_lots=1.08 and CONSUMED as ticket 249472972 (1.08 lots, open
    89.905, closed -$71.06 ≈ 1.09% of balance — corrected sizing working
    exactly as designed, and losing: baseline thesis confirmed live).
- [x] 1c. Reconcile tick size/value vs broker fills before enabling larger sizing
  - EA v3.13 source ready and packaged (`releases/mt4/unified-ea/v3.13-lot-spec/`,
    md5 8be44227c28801dc030f7c082b0b7c4d); server `mt4-lotspec-20260905` DEPLOYED
    2026-09-05 and verified (5 specs intact, health ok). Remaining user step:
    compile+attach EA in MT4 terminal. See
    `signal-algo-trade/memory/ea-v313-lot-spec-extension-2026-09-05.md`.
  - ROOT CAUSE FOUND 2026-09-06 (fill-verified, open_price=0 rows excluded):
    broker MODE_TICKVALUE is wrong by exactly 10x on WTI (field $1.00, fills
    say $0.10; 210/210 fills) and SPX500 (field $0.01, fills say $0.10; 12/12
    fills), opposite directions. XAUUSD 6/6 and BTCUSD 12/12 exact.
    Universal rule matching ALL fills: true tick value = tick_size x
    contract_size (WTI 0.001x100=$0.10, SPX 0.01x10=$0.10). USDINDEX n=2 also
    fits the rule (ratio 100x -> $1.00 = 0.01x100) but thin evidence.
    All 5 stored specs now carry point/digits/contract_size (v3.14 auto-upload
    03:13:32Z — v3.13 terminal step SUPERSEDED). PROPOSED FIX (needs approval,
    changes live sizing): computeSuggestedLots should use effective tick value
    = tick_size x contract_size when contract_size is known, not raw
    MODE_TICKVALUE. Effect: WTI suggested lots x10, SPX500 /10 vs today.
- [x] 1d. Recheck risk at executable bid/ask, reject when min lot exceeds budget
  - Server `mt4-risk-parity-20260906` DEPLOYED 2026-09-06. compute returns
    over-budget verdict: ingest skips the signal, publish returns 409
    (after validation, so invalid payloads still get 400). EA half already
    covered: ResolveOrderLots sizes at the live quote and fails closed.
- [x] 1e. H1 aggregation deterministic and closed-hour-only, skip all-synthetic hours
- [x] 1f. Pine/Go/EA parity: FB exits, BTC 50-pt cap, unsupported experimental flags
  - FIXED + DEPLOYED (`mt4-risk-parity-20260906`): Go defaults MaxStopLossPoints
    50→0, MaxEntryGapMultiplier 3→0. Four of five live pines set neither, so the
    old defaults silently dropped wide-stop/far-gap signals (BTC hit hardest).
    Only SPX sets them explicitly (kept). BTC/SPX live-file runtime tests lock it.
  - NOT FIXED: FB exits (Pine i_use_fb=true on WTI+XAUUSD) have no Go equivalent
    — Go's FB-named code is entry-retest cancellation, inactive with
    WaitForRetest=false everywhere. Needs strategy design + backtest ladder.
  - Checked inert: i_use_atr_cap/i_use_trend/i_use_zone_age all false everywhere;
    i_min_bars_rev is Pine-backtester position logic (EA one-trade rule covers it).
- [x] 1g. Dashboard `winRate30d`/`count30d` use 30d window, not all history
- [x] 1h. Remote execution queue (API→EA market orders + info queries)
  - Server `mt4-execqueue-20260905` DEPLOYED 2026-09-06 and verified
    (`exec_poll_seconds:1`, empty poll 200, SL-less MARKET_BUY 400).
    EA v3.14 source packaged (`releases/mt4/unified-ea/v3.14-exec-queue/`,
    md5 d4a9ccae9310bb474b2a66b02f07701d4a9); remaining user step:
    compile+attach EA in MT4 terminal. See
    `signal-algo-trade/memory/ea-v314-exec-queue-2026-09-05.md`.

### Phase 2 — honest baseline
- [x] Replay corrected live rules with real costs, continuous positions, engine/social split
  - FILLS RE-SIZING DONE 2026-09-06 (see
    `signal-algo-trade/memory/baseline-replay-2026-09-06.md`): 472 fills,
    corrected 1%-risk sizing, broker PnL scaled linearly. Corrected net
    -$6,512 / PF 0.74 / maxDD $6,791 (ruin at every tested balance). Only
    SPX500 positive (PF 1.36, n=27). Root dynamic: tiny stops x correct
    sizing = 2.17-lot median positions at 23-28% WR. Old 0.07 fallback lots
    were accidentally protective. Engine-regeneration replay NOT done
    (retained bars too shallow: M1 ~1-2d); 1f unfiltering effect is
    forward-looking.
- [x] Source-verify bad XAU bars and WTI gaps, do not just subtract one trade
  - open_price=0 rows (230, matches known EA sync bug
    `ea-open-price-closed-sync-bug-2026-07-20`): broker PnL sign agrees with
    signal-implied outcome 230/230, 174/230 within 15% magnitude on
    signal-entry proxy (residual = fill-vs-signal entry deviation, expected).
    Zero-row PnL total -$1.10. VERDICT: PnL trustworthy, no adjustment.
  - Synth/fabricated-bar window 08-20→08-28 (documented feed outages): only
    2 fills sourced from it (both WTI, -$8.52 actual / -$131 corrected).
    Engine was starved and the executor dead, so almost nothing traded on
    fabricated bars. VERDICT: negligible taint, baseline stands.
  - Only 1 XAU zero-row; XAU's issue was the ack gap (execution), not bars.
    WTI feed gaps = missed signals (opportunity cost, unquantifiable from
    fills), not PnL taint. No hidden trade to add or subtract.

### Phase 3 — narrow technical experiments (explicit scope only)
- [x] ATR-normalized setup measurement
  - Measured 2026-09-07 (see `signal-algo-trade/memory/phase3-atr-and-regime-2026-09-07.md`):
    recent WTI stops 1.25x H1-ATR (sane); May-Jul noise-stop era ended at the
    07-20 retune ($0.60 hard floor visible). Honest gate = current-regime:
    42 fills, corrected -$920.75, PF 0.61, WR 21.4%.
- [ ] Completed-H1 trend filter for WTI, one change at a time
  - Experiment pine built + validated (parity exact, polarity mutant
    diverges — gate is live). Stage 1 on 04-01→04-14: baseline N=1 (+14.92)
    vs filtered N=2 (+8.85, PF 2.46) — INCONCLUSIVE (N too small).
    Blocked on STALE backtest data (Mongo newest 04-17, XAU 06-17), not the
    harness (works when data exists; empty ranges hot-loop it — documented
    in memory note §4). Next: refresh import pipeline, Stage 1 current-regime.
- [ ] BTC strength 80 vs 15 under corrected execution
- [ ] No RSI/MACD stacking or tick-volume VWAP without agreed scope

### Phase 4 — validation gates
- [ ] Walk-forward + untouched holdout, neighbor params, +20% commission stress
- [ ] Target OOS PF ≥1.2 with net>0, ≥100 OOS trades or stay in shadow
- [ ] Shadow then small-risk rollout only with explicit approval, no auto-deploy

## Notes
- Live images `trading-dashboard:mt4-fix-20260905` + `signal-api:mt4-fix-20260905` deployed 2026-09-05, EA v3.12 installed.
- All 30 recent trades used 0.07 fallback lots. Do not increase size until 1b+1c pass.
- Saturday synthetic flat bars are not real observations.
- Implemented 2026-09-05 and deployed: engine `Action=OPEN` default +
  ingest defensive default restores `suggested_lots`; H1 closed/complete-only,
  sorted, skips vol=0 hours; dashboard 30d win/count from 30d window.
  Tests: `go test ./internal/api ./internal/strategy/srbreakout ./internal/store ./internal/riskgate` PASS;
  `npx tsc --noEmit` PASS; `npm run build` PASS.
  Live verify: rollouts ok, signal-api 5 symbols ACTIVE, dashboard /api/health 200.
- Blocker before sizing rollout: SPX spec implies 1.0/unit vs ~10 observed;
  WTI spec implies 1000 vs ~100 observed. Verify broker tick value/size first.
  SPX error direction risks 10x oversize if enabled unverified.
- Deployed 2026-09-05. No settings or trades changed beyond code rollout. No secrets committed.
