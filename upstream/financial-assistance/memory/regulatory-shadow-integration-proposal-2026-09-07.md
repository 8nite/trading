---
title: Regulatory shadow data integration proposal — research only
date_modified: 2026-09-07
tags: [regulatory, shadow-data, cot, schedule-13d, fund-manager, mt4, research, point-in-time, backtest, promotion]
status: proposed
related: [regulatory-shadow-data-2026-09-06, fundmanager-calibration-policy, fundmanager-backtest-harness-2026-07-09, mirofish-fm-shadow-sop-2026-09-04]
---

# Regulatory shadow data integration proposal

## Decision

**Do not integrate regulatory data into live trading now.** The deployed CFTC
COT and SEC Schedule 13D feed is a prospective, immutable shadow dataset. This
proposal defines only the research gates for a future decision. It authorizes
no code, configuration, score, debate, order, risk, or MT4 execution change.

The feed is operationally documented in
[[regulatory-shadow-data-2026-09-06]]. Dashboard rollout details are in
[`trading-dashboard/memory/regulatory-shadow-data-2026-09-06.md`](../../trading-dashboard/memory/regulatory-shadow-data-2026-09-06.md).

## Keep the hypotheses separate

| Feed | Research target | Primary question | Explicitly excluded |
|---|---|---|---|
| CFTC COT | MT4 XAUUSD and WTI baseline signals | Does positioning known at the actual collector `available_at` condition subsequent baseline-signal outcomes? | Adding COT to the active Pine strategy, changing an order, or pooling it into a Fund Manager score |
| SEC Schedule 13D | Fund Manager candidate/holding event study | Does metadata-only filing availability precede abnormal return or risk behavior versus a pre-specified matched control? | Inferring ownership percentage, reporting-person intent, activism, or a directional BUY/SELL signal from filing metadata |

These are two separate datasets, experiments, and decisions. A shared
“regulatory score” is prohibited. Current 13D rows are metadata-only, so the
13D path begins as an event study, not a trading rule.

## Point-in-time data contract

1. **COT is eligible only from actual first observation.** Use
   `available_at`/`first_seen_at` from the immutable local audit. The Friday
   `release_at_estimate` is descriptive only and must not become a historical
   trading timestamp. COT observations from before 2026-09-07 are not eligible
   for a factual first-seen replay unless a separate, frozen reconstruction
   study documents and reviews its availability assumptions.
2. **13D is eligible only from SEC acceptance.** Use UTC
   `acceptance_at`/`available_at`, then apply a deterministic “next eligible
   decision run” rule. A filing accepted after a daily decision cutoff cannot
   affect that already-completed run.
3. **Freeze every input.** Preserve source URL, raw hash, schema version,
   collection run, source status, candidate-universe snapshot, trading calendar,
   code revision, and configuration snapshot. Keep unmapped tickers, including
   the current `SMLR` issue, as explicit exclusions or errors, never guessed
   mappings.
4. **No live lookups in a replay.** A historical experiment reads only its
   frozen manifest and local materialized dataset. Source access may create a
   separately versioned research dataset, but is never allowed inside the
   simulator or after the holdout is locked.

Until a sufficient prospective record exists, report collection health and
coverage only. Do not backfill it into a performance claim.

## Pre-register each experiment before analysis

Create one short, immutable experiment specification per feed/instrument before
opening performance results. It must state:

- hypothesis and null hypothesis;
- exact universe, event definition, decision cutoff, and availability rule;
- one primary feature and one primary metric, with secondary metrics labelled
  exploratory;
- control, treatment, benchmark, transaction-cost model, and allowed parameter
  set;
- training, walk-forward, and untouched holdout dates;
- minimum sample/power requirement, failure criteria, and the one-sided or
  two-sided test used;
- source/data/code/configuration manifest hashes.

Do not choose the best COT lookback, threshold, return horizon, or 13D cohort
after inspecting outcomes. Any new variation is a new experiment with a new
holdout.

### COT → MT4 study

- **Control:** the existing XAUUSD or WTI baseline strategy, using its normal
  point-in-time bars, fills, costs, and active signal logic.
- **Treatment:** an offline, external regime label applied only after a normal
  baseline signal exists and only when the selected COT row was available. The
  first specification may test one pre-declared normalized positioning measure
  or change measure, not an after-the-fact collection of both.
- **Outcome:** paired incremental net P&L, profit factor, drawdown, trade count,
  and post-cost expectancy against the same baseline signals. Report results by
  instrument and regime.
- **Architecture constraint:** the production MT4 strategy is a pure
  price-action S&R system. A future research overlay must remain separate from
  the active Pine artifact; it may not silently turn the baseline into an
  indicator strategy.

### Schedule 13D → Fund Manager study

- **Control:** pre-specified matched issuer/day observations with the same
  candidate-universe and availability rules.
- **Treatment:** a metadata event at SEC acceptance. Aggregate or
  de-duplicate same-issuer filing clusters by a pre-registered rule; do not
  count amendments as independent evidence merely because they have new
  accession numbers.
- **Outcome:** market- and sector-adjusted forward return and risk at fixed
  pre-registered horizons (for example, 5 and 20 completed trading sessions).
  The direction is two-sided: this feed does not assume that a 13D is bullish.
- **Model boundary:** do not attempt a Fund Manager score/order A/B test until
  its replay can use a point-in-time candidate universe and point-in-time
  upstream context. The existing harness documents non-price historical
  limitations, so its output alone cannot validate an added regulatory score.

## Isolated replay protocol

1. Take before snapshots of the source manifest, code/config revisions, and
   relevant protected live database counts.
2. Create a new scratch database and experiment directory. The default trading
   database is read-only throughout; prove its sentinel counts remain unchanged
   afterward.
3. Run the disabled control first. An opt-in research wrapper with the feature
   off must reproduce the frozen baseline or explain every intended difference.
4. Run control and treatment on the identical calendar, price inputs, seeds,
   broker model, and cost model. Enforce `event.available_at <= simulated_now`
   at every decision.
5. Append run IDs, manifests, metrics, errors, and start/end times to an
   immutable ledger. Serialize heavy replays and retain failed runs as evidence.
6. Lock parameters, then run rolling walk-forward windows and one untouched
   final holdout. No tuning occurs after that holdout is viewed.

This follows the isolation and sweep-first discipline in
[[fundmanager-calibration-policy]], [[fundmanager-backtest-harness-2026-07-09]],
and the MT4 authoritative
[promotion guide](../../signal-algo-trade/memory/backtest-robustness-guide.md).

## Promotion gates

All gates below must pass. A miss means remain shadow-only and collect more
data; it never justifies weakening a threshold.

| Gate | Required evidence |
|---|---|
| Data quality | Complete availability fields and hashes, source-error accounting, frozen candidate/universe snapshots, and no inferred mapping for unresolved tickers |
| Feasibility | A pre-registered power calculation and at least 50 independent COT-aligned baseline opportunities per instrument plus 50 unique 13D issuer-event observations; event clusters must be de-duplicated before counting |
| Incremental effect | Positive pre-registered treatment-minus-control result with a confidence interval that excludes no improvement, not just a higher raw return in one slice |
| Robustness | Walk-forward and a once-only untouched holdout pass; no single trade/event contributes 60% or more of incremental result; results reported across relevant regimes |
| Realism | MT4 treatment remains positive after a 20% friction stress and still satisfies the existing G1–G4, drawdown, stable-region, and tick-unit requirements; Fund Manager treatment does not worsen its pre-specified risk metrics |
| Safety | Scratch-only writes, manifest reproducibility, disabled-control equivalence, full test coverage for availability gating, and no drift in protected live state |
| Governance | A complete written evidence package, independent review, and a new explicit user approval for a specific implementation and rollback plan |

The sample floors are intentionally stricter than a basic strategy smoke test.
They are feasibility thresholds, not proof of alpha. A power analysis may
require more observations; it may never require fewer.

## Promotion boundary

Passing research would not automatically authorize live influence. The first
permissible follow-up is a separately approved design review for an **advisory
shadow display** with a default-off kill switch. Any eventual use in Fund
Manager scoring/debate/orders/risk or MT4 signal/execution requires another
implementation proposal, full backtest and deployment review, a versioned
feature flag, explicit rollback criteria, and user approval at that time.

NautilusTrader is not part of this proposal. No execution-platform migration is
needed to collect, preserve, or study this data.

## Immediate next step

Let the guarded weekday collector accumulate prospective observations. Monitor
the first scheduled run, source coverage, and the explicit `SMLR` mapping gap.
The next deliverable is a data-readiness report, not a trading integration.
