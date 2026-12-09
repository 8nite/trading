---
title: DeepCopy follower blow-up after relay cutover (2026-11-19)
date_modified: 2026-12-09
tags: [mt4, deepcopy, relay, incident, margin-call, sizing, equity-stop]
status: active
related: [deepcopy-relay-cutover-2026-10-24, deepcopy-balance-ratio-sizing, relay-journal-lots-selfheal-2026-10-28]
---

# DeepCopy follower 11646258 lost 94% after the relay cutover

## Result
| | 2026-10-28 | 2026-12-09 | delta |
|---|---|---|---|
| Follower 11646258 | $2,167.42 | $131.25 | **−$2,036 (−94%)** |
| Master 11632704 | $1,155,905.08 | $1,163,789.57 | +$7,884 (+0.68%) |

Master stayed healthy (all 15 sessions before the 10-28 statement were green,
+$56,437 over 3 years). The follower diverged on its own. This is NOT a master
edge failure.

## Timeline (relay journal + statements)
- **10-25** cutover, `dryRun:false`. Band `minMasterLots/maxMasterLots = 0/0`
  (unfiltered), sizing mode 4 flat (balance/2350 × 0.04 → 0.03-0.04).
- **11-03** own exits disabled (`ownTPpips/ownSLpips/maxHoldHours = 0`,
  mirror-master-only). `equityStopPct=5` was the sole safety net.
- **11-04** equity stop fires once, closes 7 legs. `equityStopPct` then set to
  **0** — the only server-side stop removed 15 days before the blow-up.
- **11-05 → 11-10** master opens a 282-leg basket. Follower copies ALL of it at
  0.04-0.05, including master 0.01 starter legs (**4-5x oversize** — the exact
  v1.09 bug the cutover claimed to fix). 164 opens on 11-09, 79 on 11-10.
- **11-10 15:51** peak exposure **94 legs / 3.62 lots** on ~$2,900
  (implied by 0.05 local lots). Master at the same time: 103 legs / 1.47 lots on
  $1.16M. Follower ran ~**560x** the master's lots-per-equity.
- **11-10 20:36** band finally set to [0.03, 0.07] — 9 days after the burst
  started. Live config now only copies master legs ≥0.03.
- **11-19** 53 positions close at once with no CLOSE command → broker
  stop-out/margin call. Same sync: 179 OPEN attempts fail with `err=134`
  (not enough money). Balance collapses below ~$880.
- **11-20 → 12-09** min-lot (0.01) copies bleed the remainder to $131.25.

## Root causes (all in the live policy, none in the engine maths)
1. **`equityStopPct` set to 0** — removed the only stop; the broker did it
   instead on 11-19 (worse: 53 forced closes, no close-reason).
2. **`maxConcurrent: 0` (unlimited) + `onePerSymbol: false`** — no cap on
   aggregate exposure, so follower depth tracked the master's basket depth.
3. **Lot band inactive until 11-10 20:36** (`0/0`) — the cutover's headline fix
   (min master lots) never ran during the burst.
4. **Flat sizing ignores master lots** (mode 4, `scaleWithMasterLots:false`) —
   a master 0.01 starter leg and a 0.07 deep leg both got 0.04-0.05.
5. **Own exits disabled 11-03** — pre-migration the follower's soft TP 8p /
   SL 3p kept its depth ≤41 legs / ~1.4 lots (statement 2025-02→2026-10:
   828 trades, +$1,167). Mirror-only let it ride the whole basket.
6. **Failed-OPEN retry storm** — `result/route.ts` deleted the pending-open
   journal row on failure, so the engine re-emitted the same leg every 5s for
   the whole 900s age window (179 attempts).

## Fix applied live (Mongo `relay_configs`, 2026-12-09 11:50Z, no redeploy)
`minMasterLots 99` (freeze new opens — no master leg clears it, while
`mirrorMasterClose` keeps working so the 9 live legs still exit with the
master), `maxConcurrent 40`, `equityStopPct 0`.

Why `equityStopPct 0` while frozen: at $131 equity a 5% stop = $6.55 and the
book is already floating −$8, so it would liquidate immediately and — because
journal `closed` is authoritative and never re-copied — permanently forfeit
every leg. The stop only makes sense on a funded account.

## Resume checklist (do NOT skip)
Pre-migration the follower was a **per-leg scalper**: own TP 8p / SL 3p capped
each leg, and its depth never exceeded 41 legs. Mirror-holding a 100-leg basket
is a different (and unaffordable) strategy — that is what killed it.
1. Fund to **≥$2,000** (pre-migration balance $2,167; $131 cannot carry even
   one 0.01 leg of a 100-leg basket).
2. `closeOnly: false`, `minMasterLots: 0.03`, `maxMasterLots: 0.07`.
3. `maxConcurrent: 40` — the real exposure bound (pre-migration max depth 41).
4. **`ownTPpips: 8`, `ownSLpips: 3`** — restore the pre-migration per-leg exits.
5. **`equityStopPct: 0`** — do NOT re-enable the 5% aggregate stop at this
   depth: 40 legs × 0.034 lots ≈ $13.6/pip, so 5% of $2,000 ($100) fires on a
   ~7-pip basket wobble, liquidates everything and permanently forfeits every
   leg (closed = never re-copied). Per-leg 3-pip stops bound the same risk at
   ~$41 (2% of equity) without the hair trigger.
6. Leave sizing mode 4 (self-scales down with balance).

## Code fix (committed, NOT deployed)
1. `src/app/api/relay/result/route.ts`: failed OPEN now journals the row
   `status:"closed", closeReason:"open failed: <err>"` instead of deleting it, so
   one failed fill = one attempt.
2. `src/lib/copyEngine.ts`: `decide()` refuses new opens when the policy has
   **no exposure guard at all** (`maxConcurrent <= 0 && equityStopPct <= 0`) —
   the exact 11-19 shape — and a new `closeOnly` flag freezes opens while
   closes/reconcile keep running (replaces the `minMasterLots: 99` hack).

`tsc --noEmit` clean, `test/relay-close-reopen.mjs` 10/10 green (3 new checks).

**Deploy blocker**: a rollout re-reads `mt4-secrets/API_SECRET`, and
`PUT /api/relay/config` has returned 401 since 2026-11-10 (EA key ≠ secret).
Rolling now could 401 every EA sync and stop copying entirely. Reconcile the EA
input key on the terminal PC with the k8s secret BEFORE the next image push.

## Live policy state (frozen)
`minMasterLots: 99` (hack; swap to `closeOnly: true` + `minMasterLots: 0.03`
after the next deploy), `maxConcurrent: 40`, `equityStopPct: 0`, mode-4 sizing,
mirror-only exits. Verified via `GET /api/relay/status`: 9 open, 0 pending, EA
heartbeat fresh, no new OPEN commands.
