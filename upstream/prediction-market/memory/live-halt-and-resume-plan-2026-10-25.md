---
title: Live halt + resume plan — 2026-10-25
date_modified: 2026-11-29
tags: [polymarket, live-trading, real-money, halt, resume, gates, mirror, paper-realism]
status: active
related: [INDEX, real-money-pilot-checklist-2026-09-30, fixes-2026-09-25-paper-realism, equity-audit-2026-09-22, gate0-live-key-runbook-2026-10-03]
---

# Live halt + resume plan (operator action 2026-10-25)

## What happened

- Gate-5 auto-pilot ran its first real session **2026-10-24 ~14:35–21:56 UTC**
  (10:35–17:56 ET): 114 ledger rows, 60 money-moved (58 POSTED_FOK + 2 manual
  MATCHED shakedown), 41 pre-venue REJECTED, 13 POST_FAILED kills.
- Cash: pUSD **187.463821** vs funded 200.171523 → **realized −$12.71**,
  $0 open (all 38 windows settled per Gamma), 10W/29L bets (25.6%).
- Paper same day: **+$1,269** (equity $61,847 on $8,600 deposited, 26.3% all-time).
  Same hit rate, opposite P&L — diagnosis below.

## Diagnosis (verified, not theorized)

1. **Entry price, not signal.** Both systems hit ~26%. At 26% a hold-to-settlement
   ticket breaks even at 26¢. Live paid **31.9¢ avg** (cap 40¢ admits −EV tickets)
   → ≈ −6.3¢/share expectancy. Paper's audited edge was +3.7¢/share at ~24¢ avg
   (`equity-audit-2026-09-22`).
2. **No exit leg.** `live_exec.py:570` — v1 entries only, holds to $1/$0. Paper has
   TRIM/SELL exits (19 sells in the same 38 windows).
3. **Concentration.** Live: 38 windows / 60 tickets, one day. Paper: 1,540 windows.
   Daily sd on mirror ≈ ±$9–15 — yesterday's −$12.71 is a ~−1.8σ day, not a
   broken-edge proof, but the edge is thin.
4. **Fill realism gap (known).** 47% of live intents never fill (41 rejected +
   13 FOK-kills). Paper depth-gate exists (v4.20) but paper still fills where the
   venue kills — overnight Oct-23/24 shows live REJECTED rows on paper-filled
   intents. Venue-depth calibration is open work.
5. **No adverse selection.** Verified: filled 26.7% would-win vs rejected 29.3% vs
   failed 7.7% (69 windows mapped to Gamma). The venue isn't cherry-picking.

## Halt (done 2026-10-25 ~00:58Z, clean)

- `k8s/polymarket.yaml`: `ENGINE_LIVE_TRADING_ENABLED` + `ENGINE_LIVE_AUTO_PILOT`
  `1` → `0` (the yaml's own documented kill switch), `kubectl apply`, rollout
  clean. Verified: `/api/engine/live/status` → both false, `total_fills` frozen
  at 114, paper engine recovered (equity $61,984, restart-recovery intact).
- Gate-1 log: anchor pod `polymarket-6dccf8b44c-vhd2b` (since 19:41:35Z) →
  new pod running ~22:57:57Z, gap ~13s + warmup. Planned, no unplanned restarts.
- Funds stay in wallet: $187.46 pUSD. Winners fully auto-redeemed (10/10 tokens
  read 0.000000), losers are $0 dust (leave; sweeping costs gas > value), no open
  windows (69/69 Gamma-closed), no resting orders (FOK-only by design).
- Commit `9c639da` pushed to origin/main.

## Mirror tool (done, `scripts/mirror_live.py`)

Read-only replay of paper fills through the live gates (40¢ cap, size 5, $1 min
notional, 8–18 ET, 60s cutoff, 2/window/hr, one-window slot + 30min hold, 15min
kill-cooldown, $100/day UTC cap) with seeded FOK-kill Monte Carlo (18.3%
calibrated from 13 kills / 71 venue attempts) and Gamma settlement. Caught and
fixed a real fidelity bug during validation (kill must clear `slot_free_at`,
mirroring `release_slot` row-delete semantics).

- 7d (Oct 18–24, 45,682 paper fills): 218 mirror accepts/draw; **mean +$7.76,
  sd $20.08, p5 −$23.86, p95 +$40.98** (200 draws). No-kill +$37.72.
- Static gates validated tick-faithful: **59/60 live fills pass** (1 edge ts).
  Dynamic path is distributional (kill timing unknowable) — correct by design.
- Mirror win rate 36.7% (gates select better tickets) vs live 25.6% on 39 bets.

## Resume gates (all must be green; operator clears each)

- [x] **R2 — Mirror edge proof (RESULT 2026-10-25: FAIL at every cap).**
  30d sweep (Sep 24–Oct 25, 173,007 paper fills, ~900/774/732/684 mirror bets
  per cap, 200 MC draws, 18.3% kills, Gamma-settled):

  | Cap | Bets | No-kill | Mean (kills) | sd | EV/share | lower 95% CI |
  |-----|------|---------|--------------|----|----------|--------------|
  | 40¢ | ~924 | +$26.63 | +$29.82 | $39.01 | +1.81¢ | **−2.81¢** |
  | 30¢ | ~778 | −$81.53 | +$0.03 | $38.01 | −0.02¢ | **−4.13¢** |
  | 28¢ | ~726 | +$52.43 | +$29.12 | $32.16 | +1.53¢ | **−2.18¢** |
  | 26¢ | ~667 | −$27.79 | +$9.29 | $35.38 | +0.47¢ | **−2.68¢** |

  No cap clears the bar (lower CI > 0). Non-monotonicity (30¢ ≪ 28¢/40¢) is
  band variance, not a tunable slope. **Cap-tuning alone cannot justify resume.**
  Command: `scripts/mirror_live.py --fills <dump> --gamma-cache <cache>
  --draws 200 --price-cap {40,30,28,26}` (dumps via read-only pod query, see
  script header).

- [x] **R2 addendum — live faithful-lane settle (RESULT 2026-10-28: FAIL,
  consistent with the sweep).** First faithful days of the online lane
  (slot-fix `v4.50-mirror-slotfix` in place; the 60 fail-open Oct-26 accepts
  were purged, first faithful day Oct-27 08:00 ET): **34 accepts, 9W/25L
  (26.5%), avg entry 33.6¢, staked $57.15 → payout $45.00 → net −$12.15
  (−21% ROI, ≈−$13 with ~0.47¢/share gas)**. Oct-27: 32 rows −$8.55;
  Oct-28: 2 rows −$3.60. Winners avg 32.2¢ vs losers 34.1¢ — no price
  discrimination. Same hit-rate at same prices as live 10-24 (25.6% /
  31.9¢ / −$12.71), smaller notional. Method: ad-hoc Gamma settlement pass
  via HK proxy (all 18 windows closed; no-kill path only — the online lane
  models no kills by design). **The gates filter volume, they do not add
  edge. Resume still needs an entry-edge fix, not tighter caps.**
- [x] **R3 — Mirror/paper divergence memo (RESULT 2026-10-25).** Same 30d:
  paper bought **$302,852** (159,910 fills, avg 30.4¢) and **sold back $230,606**
  via 12,825 TRIM exits — 76% of buy notional recycled through the exit leg.
  Only $18,603 (6%) of paper flow sits in mirror-eligible windows; 94% is
  unreachable to live (other windows/sizes/40–60¢ band/off-hours). Same-week
  check: paper +$8,823 (equity Oct 18→25) vs mirror +~$30. The profit engine is
  the EXIT leg + sizing + coverage, not the entries. Porting conclusions: live
  needs TRIM exits (currently entries-only, `live_exec.py:570`) before any
  envelope can be +EV — a cap change is not a substitute.
- [ ] **R1 — Loss halt feed (blocking, checklist follow-up).** UNCHANGED: no
  resume without it.
- [ ] **R4 — Constrained resume envelope.** BLOCKED on R1 + (R2 pass or exit-leg
  port). If exits are ported and mirrored green, resume per original spec
  ($25/day, proven cap, 20 bets/day max, 5 green days to full $100).
- [ ] **R5 — Ops green.** Unchanged.

## Open work (R2 failed — this is the critical path now, not a side quest)

- ~~Port TRIM exits to live (highest leverage)~~ REJECTED 2026-10-25
  (mirror-with-exits): 30d / 40¢ / 12,765 paper TRIMs piggybacked → no-kill
  **−$153.11** vs buy-and-hold +$26.63. Mechanism: exits take ~1,230
  eventual-winning shares early at ~58–70¢ (give up ~$0.35–0.42/share vs the
  $1 redemption) to recover ~$116 on losers — net destroys the subset's edge
  (7d MC: mean −$20.81, sd $32.60, lower CI −7.35¢, also fails R2). Paper's
  TRIM fits paper's book (bigger sizes, 76% notional recycle); on 5-share
  lottery tickets it caps exactly the upside that pays for the losers. Do NOT
  port TRIM as-is. A live-native exit (take-profit only ≥75–80¢, hard cut
  <15¢) is a NEW strategy — mirror-testable, not started.
- Venue-depth calibration: paper filled intents the live guards rejected overnight.
  Record touch depth on paper fills; kill model keyed to marginal depth.
  (Calibration note 2026-10-25: live's 13 kills skewed loser-side — 1/13
  would-win vs 26.7% filled — so the outcome-blind 18.3% kill model is
  conservative; true venue friction is likely gentler than modeled.)
- Confirm-fail modeling: confirm-step failures leave no ledger row (tape only);
  bound their rate from `engine_tape` auto_skip notes before trusting MC tails.
- Engine-native mirror mode (optional): encode as `ENGINE_PAPER_MIRROR_LIVE=1`
  for continuous shadow tracking once a mirror variant shows edge.

## 2026-11-29 Addendum: Unified Parity `v4.56` + Chainlink 60s-TWAP `v4.57` (Live Flags Still OFF)

- **R1 + Parity + V2 Fees + Gamma Deployed**: `v4.56-unified-parity` wired R1 equity floor (`ENGINE_LIVE_EQUITY_FLOOR_USD=162.46`, auto-sets `repo.set_halt` + Telegram), exact Polymarket V2 fee curve (`0.07*p*(1-p)*shares`, `$0` gas), Gamma `rec["id"]` fix (`ENGINE_GAMMA_SETTLE_WAIT_S=300`), and full Paper/Mirror/Live parity (`MIRROR_VERSION=4`, `5–15sh <=60¢`, `24/7`, `4` slots, inventory-clamped `TRIM SELL` FOK exits, walked-book FOK signing, MiroFish live parity).
- **7-day `--parity` Replay (`100` draws) & Benchmark Discovery**: Replay (`537` accepts, `133` exits) printed **`-$106.21` no-kill / `-$137.19` MC mean** (`EV/share -4.32¢`, lower CI `-7.38¢`). Auditing `282` full-paper windows vs official Gamma revealed Paper's `+$512.52` was phantom (`-$247.48` vs Gamma / `-$382.77` after V2 fees) because `first_tick` vs Chainlink `60s-TWAP` produced `15/15` adverse disagreements (`$770` vs `$0`).
- **Root Fix Deployed (`v4.57-twap-parity`)**: Enabled `ENGINE_TWAP_BENCHMARK_MODE=1` (`open_twap_60s` + projected closing TWAP + `2.0 bps` basis deadzone). Live remains disarmed (`ENGINE_LIVE_TRADING_ENABLED=0`, `$187.46 pUSD` untouched) pending 3–7d truthful `v4.57` Paper + Mirror `v4` validation. See [[unified-parity-v4.56-v4.57-2026-11-29]].
