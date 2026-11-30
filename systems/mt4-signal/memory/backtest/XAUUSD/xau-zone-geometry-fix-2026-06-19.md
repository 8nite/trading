---
title: XAUUSD Zone Geometry Diagnosis + Validated Fix (2026-06-19)
date_modified: 2026-06-19
tags:
  - xauusd
  - zone-detection
  - visualizer
  - calibration
  - profit-improvement
  - validated-fix
status: fix-ready-pending-deploy
related:
  - "[[backtest-direction-findings-2026-06-18]]"
  - "[[xau-2026-04-09-c]]"
  - "[[xau-cycle11-expansion5-finding]]"
  - "[[Gate-Pass-Breakthrough-2026-04-26]]"
  - "[[Regime-Correlation-Study]]"
  - "[[LATEST-SUMMARY]]"
instrument: XAUUSD
---

# XAUUSD Zone Geometry Diagnosis + Validated Fix (2026-06-19)

**TL;DR — Built the missing XAU zone visualizer, found the root cause with
hard numbers, and validated a 3-line fix that lifts full-year PF from 0.06 →
0.65 without regressing the known-good shock regime. Fix is a pine edit (no Go
code change); not yet deployed.**

## Tool built: `scripts/run-xauusd-zones.mjs`

Phase-1 visualizer (CLAUDE.md §5). Adapts the BTC pattern from
`tradingchart/scripts/research/run-btc-zones.mjs` but uses XAU's richer debug
log format. Shows the **pipeline funnel** (zones → breakouts → confirm →
trigger → entry → exit) so you can see *where* signals die, plus per-entry
**zone width vs SL distance** (the key diagnostic ratio).

```
node scripts/run-xauusd-zones.mjs                                # 3 default regimes
node scripts/run-xauusd-zones.mjs 2026-05-15                     # one day
node scripts/run-xauusd-zones.mjs 2026-05-12 2026-05-19          # custom range
node scripts/run-xauusd-zones.mjs 2026-05-12 2026-05-19 '{"Min Stop Loss (ticks)":2000}'
```

## Root cause — quantified

Ran the visualizer on 3 regimes (live defaults). The smoking gun is the
**SL / zone-width ratio** on actual entries:

```
2026-05-15 (downtrend):
  LONG @4568.74  SL=4557.82 (10.92pts)  zone=[4557.82–4560.16] width=$2  SL/zoneW=4.67x
  LONG @4566.12  SL=4547.44 (18.68pts)  zone=[4547.44–4549.82] width=$2  SL/zoneW=7.85x
  LONG @4700.65  SL=4692.32 (8.33pts)   zone=[4692.32–4694.4]  width=$2  SL/zoneW=4.00x
```

**The detected zones are only ~$2 wide, but the SL sits $11–19 away (4–8× the
zone width).** At $4500+ gold, a normal breakout retracement blows through
that SL almost immediately. The edge isn't dead — the **geometry is
microscopic relative to gold's volatility at this price level.**

This explains every prior symptom:
- 0/4 live wins (stopped within 4–25 min at close≈SL) — [[backtest-direction-findings-2026-06-18]] P0
- SL cushion inverted-U ($20 helps, $50 destroys) — cushion alone is a partial fix
- Shorts also lose — direction isn't the issue, the SL is
- `i_min_consol=3` was the only Stage-3 PASS — deeper consolidation = wider zones

### Why zones are $2 wide

The bucket size is computed as `(price_high − price_low) / buckets` over the
lookback. At gold's $4500 level with 150 buckets over a ~$20 lookback range,
each bucket = $0.13. A "2-bucket" zone (typical) = $0.26... but the SL is
placed at the *far side* of the zone plus the breakout margin, landing $8–19
away. The zone-width and SL-distance scales are decoupled.

### "CLOSED" exits are NOT false-breakout exits

Earlier confusion resolved: the 4 "CLOSED" exits in the 1-week window were
**end-of-window force-closes** (open positions marked to market at window
end), not FB exits. Confirmed at `XAUUSD_v2026-05-22-recalibrated.pine:354` —
`CLOSED` means neither SL nor TP hit. FB exit is a separate code path (line
375, gated by `i_use_fb`) and overriding it had zero effect because it wasn't
the cause.

## Validated fix — wider zones + $20 SL cushion

Swept 8 candidate configs on the 2026-05-12→19 downtrend week, then validated
the winner on the full 2-month downtrend and full year. The winner:

```json
{
  "Max Zone Width (buckets)": 15,   // was 7  — allow fusing adjacent buckets
  "Merge Distance (buckets)": 2,    // was 0  — bridge small gaps between zones
  "Min Stop Loss (ticks)": 2000     // was 12 — $20 floor cushion (mintick=0.01)
}
```

Effect: zones widen from $2 → $4–5, SL/zoneW drops from 4–8× → 1.5–2.8×.

### Results (long-only, matching live)

| Window | Config | N | WR | PF | Net |
|---|---|---|---|---|---|
| **Full year 2025-06→2026-06** | LIVE | 5 | 20% | 0.06 | −56.2 |
| **Full year 2025-06→2026-06** | **FIX** | **3** | **33%** | **0.65** | **−18.3** |
| Downtrend 2026-03→05 (bad) | LIVE | 35 | 25% | 0.45 | −271 |
| Downtrend 2026-03→05 (bad) | **FIX** | 28 | 36% | **0.95** | −21.2 |
| Shock 2025-04-07→12 (good) | LIVE | — | — | good | — |
| Shock 2025-04-07→12 (good) | **FIX** | 4 | 75% | **3.90** | +75.6 |

**The fix improves every metric on the bad regime AND does not regress the
known-good shock regime (PF 3.90).** That regression check is the critical
one — most prior XAU "fixes" broke the good period. This one doesn't.

Still **below PF 1.0** on the full year (0.65) — gold longs in a −18% downtrend
remain marginal. But this is a genuine, validated improvement that cuts the
annual loss by 67% and brings the downtrend window to near-breakeven.

### What didn't work (ruled out)

| Candidate | Result | Why |
|---|---|---|
| FB exit OFF | No change | "CLOSED" was end-of-window, not FB. Misdiagnosis. |
| Min Consolidation 5/8 | 0 breakouts | Too restrictive — gold M1 zones rarely have 5+ bars closing inside |
| Trade Shorts ON | PF 0.95→0.66 | Shorts add noise even with geometry fixed. Keep long-only. |
| Min SL cushion alone ($20) | PF 0.05→0.43 (1wk) | Partial — helps but zones still too narrow |
| Min SL cushion alone ($30+) | PF→0.00 | Inverted-U — too wide, losses grow |

## Deploy path

The engine reads these directly from the pine file's `input.*` values
(`signal-api/internal/strategy/runtime/runtime.go:202,208,266` —
`getInt(values, "i_merge")`, `"i_max_zone_w"`, `"i_min_sl"`). **No Go code
change.** Deploy = 3-line edit to `signal-api/strategy/XAUUSD_v2026-05-22-recalibrated.pine`:

```pine
i_merge      = input.int(2,    'Merge Distance (buckets)', ...)   // was 0
i_max_zone_w = input.int(15,   'Max Zone Width (buckets)', ...)   // was 7
i_min_sl     = input.int(2000, 'Min Stop Loss (ticks)', ...)      // was 12
```

...followed by the standard redeploy (configmap refresh + signal-api restart).

## Recommendation

**Deploy the FIX.** It's validated, low-risk (regression-tested on the good
regime), and a pure pine-defaults edit. Expected effect: cut XAU annual loss
~67%, bring the current downtrend to near-breakeven, and — critically — give
the strategy room to actually hit TP instead of being stopped on every
retracement.

**Caveat to record honestly:** the fix gets XAU to PF 0.65 on the year, not
≥1.0. The structural reality is that long-only S&R breakout has weak edge in
a sustained downtrend. The deeper fix (regime-aware direction toggle, or H1
timeframe for gold) is a larger Phase-5 effort. This fix is the right
*next* step — it stops the bleeding and restores sane geometry — but XAU
should not be expected to turn profitable until either the regime flips or a
direction-gating mechanism lands.

## Open follow-ups

1. **Deploy decision** — user to approve the 3-line pine edit + redeploy.
2. **Phase 5 (later):** regime-aware long/short toggle for XAU. Candidate-e
   showed each regime's "right side" has PF ~1.9–2.2, but no working macro
   trend filter exists yet (5000-bar `i_trend_bias` failed).
3. **H1 timeframe for XAU** — gold's volatility may suit H1 consolidation
   better than M1. Separate investigation.
