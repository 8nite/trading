---
title: Polymarket mirror settle check — 2026-10-28
date_modified: 2026-10-28
tags: [polymarket, prediction-market, mirror, shadow, live-trading, halt]
status: active
related: [polymarket-live-halt-2026-10-25, polymarket-mirror-panel-2026-10-26, polymarket-live-results-2026-10-24]
---

# Mirror-as-live settle check (2026-10-28 ~12:20Z, ad-hoc, read-only)

Live stayed paused (`ENGINE_LIVE_TRADING_ENABLED=0`, fills frozen at 114,
pUSD 187.46, recon GREEN). Mirror lane (`ENGINE_PAPER_MIRROR_LIVE=1`,
engine `v4.50-mirror-slotfix`, pod 0 restarts since 2026-10-27T01:43Z)
recorded **15,916 verdicts → 34 MIRROR_ACCEPT (0.21%)**, all BUY, 5-share,
TAKER-only, avg entry **33.6c**.

## Settled result (adhoc Gamma pass via HK proxy, all 18 windows closed)

- **9W/25L = 26.5% hit, staked $57.15, payout $45.00, net −$12.15 (−21% ROI)**
  (≈ −$13 all-in with ~0.47c/share gas per shadow-recon).
- Oct 27: 32 rows, −$8.55. Oct 28: 2 rows (day young, off-hours gate), −$3.60.
- Winners avg 32.2c vs losers 34.1c — no price discrimination.

## Verdict: mirror replicates the live −EV, gates did not fix it

Live 10-24 was 10W/29L (25.6%, avg 31.9c, −$12.71). Mirror at 26.5% /
33.6c loses at the same rate on smaller notional. Breakeven needs >33.6%
hit. The Gate-5 envelope (40c cap, slot 1-at-a-time, $100/day cap,
trading-hours, TAKER-only) is proven working by the funnel (size≠5:
3,422; TRIM≠TAKER: 1,336; daily-cap: 853; off-hours: ~6k; price-cap +
notional-floor binding intraday) — but selectivity ≠ edge. **Do NOT resume
live on these gates alone; R-gates need an entry-edge fix (price→prob
calibration), not tighter caps.**

## Infra issue (FIXED 2026-10-28 ~18:55Z, operator go-ahead)

- `polymarket-fetch` CronJob was stuck 29h: job `polymarket-fetch-29884695`
  `ImagePullBackOff` (pinned `v4.47-auto-cooldown`, pruned — registry keeps
  ~13 tags) + `concurrencyPolicy: Forbid` blocked all new fetches.
  Fixed: cron image bumped to `v4.50-mirror-slotfix` (matches engine),
  stuck job deleted. Next scheduled run completed in ~7m
  (`last_fetch` 2026-10-28T18:55:06Z OK, 75 markets: 1000 scanned, 75
  in-scope, 23 out-of-scope purged — normal scope filter).
  NOTE: this is a cluster-only patch. Upstream `~/prediction-market/k8s`
  still pins the old tag — next upstream apply will revert it unless the
  manifest is bumped there too.
- Engine otherwise healthy: latency median 83ms/p95 289ms (was 4.6s
  baseline); paper equity ~$65.6k (old unconstrained strategy, NOT mirror);
  shadow-recon: TAKER 100% / TRIM 99.8% pilot@1 fill — venue depth healthy.
- No mirror-settle cron exists; dashboard shows counts+funnel only (honest).
  Numbers above are ad-hoc, not recon-official.
