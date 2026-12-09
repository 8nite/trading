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

## 2026-12-09: secret key + entry/exit parity verified
- The "PUT /api/relay/config 401 since 11-10" was **operator error, not a
  secret mismatch**: `mt4-secrets/API_SECRET` authenticates against the running
  pods (PUT with it → 400 `Need {accountId, patch}`, i.e. auth passed). Both
  EAs already hold that key and both feeds are fresh (master 1 s, follower 5 s).
  No rotation was needed for the rollout; rotate only as hygiene, and remember
  the same key feeds **three** EAs: `DeepCopy_Relay`, `SignalUploader`,
  `TradeSyncer` (`APIKey` input).
- Entry/exit parity: `/api/signals` POST is a **full replace per account**
  (deletes tickets absent from the incoming open list), so a master close
  removes the leg and the relay emits CLOSE for the copy. Live check: all 9
  open copies still had their master ticket in `signals` (orphans 0) and the
  last closes read `mirror master closed #<ticket>`. Engine tests: same
  symbol+direction, 0.03 lots; master gone → CLOSE; no close while the master
  leg is open; no own TP/SL/hold.
- Key retrieval (human, never through the agent):
  `kubectl get secret mt4-secrets -n mt4 -o jsonpath='{.data.API_SECRET}' | base64 -d; echo`
- **Never `kubectl apply -f k8s/deployment.yaml`**: it carries a placeholder
  `mt4-secrets` (API_SECRET + MONGODB_URI = `REPLACE_ME`) and `replicas: 1`
  while the live deployment runs 2 pods. Use `kubectl set image`.

## 2026-12-09: deployed relay-20261209b (closeOnly live)
Image `registry.nexvision.cc/8nite/mt4-safe-algo:relay-20261209b` rolled out
2/2 pods via `kubectl set image` (never `kubectl apply -f k8s/deployment.yaml`
— placeholder secret + `replicas: 1`). Brings live: failed-OPEN journaled as
closed, the unbounded-policy guard, `closeOnly`, and `closeOnly` in the config
PUT allowlist. Freeze is now the clean form: `closeOnly: true` +
`minMasterLots: 0.03` (band target), verified `PUT → 200`, relay sync 1 s,
9 open, 0 pending.

## 2026-12-09: new funded follower 898396 (live) — single-size band
Old follower 11646258 stays frozen (`closeOnly: true`, 9 legs exit with the
master). New account **898396** ($5,000, `DeepCopy_Relay` v2.02, same
`mt4.nexvision.cc` base, plain symbols) is live with:
`minMasterLots = maxMasterLots = 0.03` (single master size), flat `0.03`
(mode 0, hardMax 0.03), `maxConcurrent: 40`, `onePerSymbol: false`,
mirror-only exits, `equityStopPct: 0`, `maxSignalAgeSec: 900`, `dryRun: false`.

Single-size comparison from the master statement (35,588 tickets), follower
P&L scaled to 0.03 flat:

| master size | n (3y) | net @0.03 | win% | maxDD | per trade | n (12m) | net 12m |
|---|---|---|---|---|---|---|---|
| 0.01 (excluded) | 29,164 | −$9,752 | 83 | $11,346 | −$0.33 | 9,826 | −$3,862 |
| 0.02 | 1,769 | +$3,633 | 70 | $1,202 | +$2.05 | 669 | +$766 |
| **0.03** | 873 | **+$3,331** | 77 | $758 | +$3.82 | 337 | +$1,044 |
| 0.05 | 1,213 | +$2,347 | 78 | $2,218 | +$1.94 | 184 | +$1,109 |
| 0.07 | 223 | +$1,380 | 44 | $209 | +$6.19 | 85 | +$384 |

Chosen **0.03**: 2.4x the total profit of 0.07 and 3.9x the sample (1.2 vs 0.3
trades/day → a read in ~3 weeks instead of ~3 months); DD is 15% of a $5k
account. 0.07 wins per-trade ($6.19 vs $3.82) and DD ratio (6.6 vs 4.4) but is
too slow to evaluate. Switch is one PUT: `minMasterLots/maxMasterLots = 0.07`.

Caveat: per-ticket attribution inside a grid overstates the deep legs (they
carry the basket), so the live A/B is the real test — record the balance at
trial start/end, or join `relay_copies.masterTicket` to a fresh master
statement for an exact attribution.

## Resume checklist (do NOT skip)
Pre-migration the follower was a **flat-0.03, mirror-hold copy**: 100% of the
2025-02 → 2026-07 statement is 0.03 lots, median hold **95.6 h**, median win
**+$10.74 (~36 pips)** — it held every leg until the master closed it. The
8p/3p soft exits were a relay-era experiment (10-25 → 11-03), not the v1 model;
the 11-03 switch to mirror-only was correct.
1. Fund to **≥$2,000** (pre-migration balance $2,167; $131 cannot carry even
   one 0.03 leg — 0.03 lots is $3/pip ≈ 2.4% of equity per pip).
2. `closeOnly: false`, `minMasterLots: 0.03`, `maxMasterLots: 0.07`.
3. `maxConcurrent: 40` — pre-migration max depth was 41 legs (41 × 0.03 =
   1.23 lots); this is the exposure bound that was missing on 11-19.
4. `sizing.mode: 0`, `fixedLots: 0.03`, `hardMaxLots: 0.03` — flat 0.03.
5. `ownTPpips/ownSLpips/maxHoldHours: 0` (mirror-master only).
6. **`equityStopPct: 0`** — at 40 legs × 0.03 (~$12/pip) a 5% stop fires on a
   ~8-pip wobble, liquidates everything and permanently forfeits every leg
   (closed = never re-copied). The leg cap is the guard.
7. Keep the `[0.03, 0.07]` band: the v1's 60s poll only ever caught long-lived
   legs (median hold 4 days) — with the relay's 5s sync and no band, the 40-leg
   cap fills with 0.01 starters (the losing side of the pyramid) and never
   reaches the deep legs.

## Currency pairs: 28/28, no gaps
Pre-migration follower, relay-era journal and the master's open book all cover
the **same 28 FX pairs** (audcad, audchf, audjpy, audnzd, audusd, cadchf,
cadjpy, chfjpy, euraud, eurcad, eurchf, eurgbp, eurjpy, eurnzd, eurusd, gbpaud,
gbpcad, gbpchf, gbpjpy, gbpnzd, gbpusd, nzdcad, nzdchf, nzdjpy, nzdusd, usdcad,
usdchf, usdjpy). No missing pair, no extra pair, no symbol suffix needed
(353 copies filled on the raw symbol). Relay mix is close to pre-migration;
eurgbp/eurchf are under-weighted (1.1%/1.7% vs 3.1%/3.5%) and gbpusd
over-weighted (5.7% vs 4.1%) — noise, not a config fault.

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

## Live policy state (frozen, pre-Aug-2026 profile loaded)
Flat `0.03` (mode 0, `fixedLots`/`hardMaxLots` 0.03), band `[0.03,0.07]`
(live build frozen via `minMasterLots: 99` until the balance supports it),
`maxConcurrent: 40`, mirror-only exits, `equityStopPct: 0`, `closeOnly: true`.
Verified via `GET /api/relay/status`: 9 open, 0 pending, EA heartbeat fresh, no
new OPEN commands. Resume = fund ≥$2,000, set `minMasterLots: 0.03` +
`closeOnly: false`.
