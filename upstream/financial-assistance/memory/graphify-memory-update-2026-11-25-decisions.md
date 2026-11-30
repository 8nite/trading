---
title: Graphify Memory Update 2026-11-25 (decisions)
date_modified: 2026-11-25
tags: [graphify, kb-refresh, fund-manager, decisions, debate-veto]
status: active
related: [[graphify-memory-update-2026-11-25]], [[fundmanager-calibration-policy]]
---

# Graphify Update Nov 25 (decisions)

Background KB refresh, no transcript; post-11-25-stamp delta is the 11-25 FM
advisory decisions brief (`ai-team/decisions/2026-11-25.md`, landed after the
11-25 stamp). Routine items deferred per #2015 (manifest gap intentional).

## NEW 11-25 decisions: all-HOLD, 6 engine BUYs all debate-vetoed, zero BUY votes

Signal run `20261125-185227` scored 6 (ALSN/CVSA/CTAS/URBN/CBOE/LRN); all six
went to debate and ALL were vetoed with ZERO buy votes — incl. unanimous
0/0/5 SELL on CVSA (conf 0.81, insider net-selling) and the day's strongest
print CTAS (+0.5122, trending) drawing SELL 0/1/4. UTHR engine-BUY (+0.5023)
self-skipped as held no-re-buy; INGR +0.1627 below threshold; NFG re-eval
missing output 2nd straight day (pipeline gap, HOLD per missing-data rule).
Book unchanged (INGR/NFG/UTHR); sole order was SPY HEDGE_COVER 1sh @717.91
(hedge sleeve, out of cooldown/no-day-trade scope). Rules: breaker pass
(dd 0.86%, VIX 27.9), cooldown/cancel verified FRESH in Mongo (FSS 08-20/08-18),
concentration warn INGR 52% / NFG 42% (no adds).

## Durable lessons

- Settled 11-20 outcomes cut BOTH ways: fund-carry wins (LRCX +7.03%/+2.83%
  alpha, EXLS +5.08%) vs tech-without-catalyst failures (TILE −19.99%,
  CVSA −11.05%) — engine not uniformly wrong, but academic when live debates
  draw zero BUY votes.
- Lesson-boundary rule restated: settled lessons describe JOURNALED outcomes,
  never override block rules (debate-veto/watchlist-only) either way.
- NFG held re-eval missing-output ×2d is a data-pipeline gap needing a look,
  not a trade signal; missing data defaults to HOLD.
- Recurring debate risk-flag texture: stagflation + strategy losing streak
  (30d Sharpe ≈ −4.4/−5.25) + elevated VIX (~28) across nearly every debate.
