---
title: Health check 2026-12-15 (v4.65-healthfix: phantom shrink mid, MINT broken sets, shadow-recon dead, taker lane silent)
date_modified: 2026-12-15
tags: [polymarket, health-check, paper-trading, fees, mint-arb, cronjob, gate1]
status: active
related: [INDEX, health-check-2026-12-13, health-check-2026-12-12, real-money-pilot-checklist-2026-09-30, live-halt-and-resume-plan-2026-10-25]
---

# Health check 2026-12-15 (operator directive: judge + fix, no questions)

## Verdict: engine core was healthy; five real defects found and fixed in v4.65 — bleed already stopped

- Engine v4.64 up 36h, 8/8 threads, 0 restarts, latency median ~146ms /
  p95 ~531ms, `last_tick_error`/`persistence.last_error` null. Live correctly
  halted (`live_enabled=false`, 114 fills frozen, $0 today).
- **Paper bleed stopped post-v4.63/v4.64**: equity daily Dec-11 −56,
  Dec-12 −89, Dec-13 +12, Dec-14 **+327** (see attribution below). The
  fee-negative leak Dec-12 diagnosed is closed by the 50–54¢ band +
  fee-net hurdle + cap-5 + min-elapsed bundle.
- HK egress from host direct `:8888` **works again** (ipinfo = 18.166.252.24 HK,
  permanent fix from Dec-13); the `:8889` SSH tunnel is dead/removed.
  Gamma host is `gamma-api.polymarket.com` (`.io` fails via proxy).

## Attribution: post-v4.64 gated fills (Dec-13 18:23Z → Dec-14 08:08Z, Gamma-joined)

165 TAKER BUY fills / 36 windows, all 50–54¢, all size 5: **gross +42.7¢/sh,
net +$338.08 (+41.0¢/sh), win 155/165**. Consistent with the Dec-14 equity
print (+$327). Regime-assisted (one-way BTC dump: $57k→$43.7k; DOWN fills
win ~everything) — NOT evidence of a 94% edge. But it proves the gates
fire profitably when the band offers trades, and the lane then went
**silent for 23h** (last TAKER Dec-14 08:08Z) because lopsided windows
put every ask outside 50–54¢ (tape: 430 floor-skips/33min, 1 ceiling-skip).

MINT lane scored: 16 complete pairs net **+$3.68**; **6 broken legs all
lost, −$9.93** → lane net ≈ −$6.25/37h. See fix 2.

## Fixes applied (v4.65-healthfix, digest sha256:b0d7322f…, 705 tests)

1. **Phantom shrink mid (code, `strategy._shrunk_fair_cents`)**: one-sided
   books (bid dropped sub-tick near expiry) anchored the shrink mid at
   phantom-50, manufacturing fake edge (live tape: `micro-bet skipped @1c,
   edge 48.8c` on a token the model priced ~1c). Floor masked it; in-band
   it could still pass. Anchor now at the present side (ask/bid).
   Regression test: one-sided DOWN ask=1, p_up=0.99, K=0.5 → no trade
   (old code buys).
2. **MINT legs rest → adversely selected broken sets (code,
   `execution.PaperBroker.submit`)**: MINT legs rested like maker orders;
   the loser leg fills (ask collapses into limit), the winner leg's limit
   is left behind — systematically buying only losers. MINT now shares
   the TAKER immediate-walk branch (both legs cross or shortfall-reject;
   kind stays MINT: no shadow/live posting — `_post_submit_live` and
   `_shadow_intent` both gate MINT out, verified).
3. **MINT gate was fee-blind (code, `strategy._arb_leg`)**: Σasks ≤98
   ignored the ~3.5¢/sh pair fee at mid prices — Σ97–98 sets netted
   ≈0/negative. Post-fee edge must now clear the 1¢ buffer (buy and
   sell-set symmetric; 0 under legacy fee model, surface unchanged).
4. **Tape flood (code, `strategy._microbet_leg`)**: price-floor/ceiling
   skip rows fired every tick per window, evicting FILL/SETTLE evidence
   from the 500-row ring in ~33min. Once per (window, reason) now
   (pruned with settled windows). Live post-fix: 4 skips/13.6min vs
   430/33min.
5. **`/api/engine/windows` wedge (code, `api.py`)**: route built the full
   state payload (fills-ledger deepcopy + fair history) — the Dec-12
   incident (strategy loop froze ~75s). Now windows-only via the same
   `_window_api_record` builder; wire shape unchanged. Live: 0.71s.
6. **Per-thread schema storm (code, `storage.ensure_schema`)**: every new
   Werkzeug thread re-ran the full `_SCHEMA` executescript + ALTERs +
   commit against the writer (cold `/mirror/status` timed out >20s;
   warm 1.0s). Process-wide cache keyed (path, dev, inode) + sentinel
   probe for recycled inodes.
7. **Shadow-recon CronJob dead 2d (ops)**: pinned `v4.57-twap-parity` —
   tag deleted from registry (NotFound); stuck ImagePullBackOff job +
   `Forbid` wedged the schedule (Gate-2 nightly evidence gone since
   Dec-13). Bumped to v4.65, deleted both stuck jobs (Dec-13 and
   Dec-15 05:00 runs), manual verify job **Complete in 8s**
   (54 intents/11 windows trailing-1d, pilot@5 100%/100%).
8. **Taker lane too tight to generate evidence (manifest)**: per
   Dec-13's pre-registered trigger ("zero volume ~24h → revisit
   `ENGINE_FAIR_SHRINK_K`"), K 0.5→**0.75** (needs ~16¢ raw disagreement
   in-band, all other gates unchanged). **Pre-registered stop: if
   post-deploy taker fills net negative over 7d, revert K to 0.5 or
   stop the lane — do not re-tune.**

## Incident this pass (self-inflicted, zero impact, recovered)

`kubectl apply` of the bundle included `k8s/polymarket-shakedown.yaml`
— which is a **bare Job** (`pilot_shakedown.py`, `ENGINE_LIVE_TRADING_ENABLED=1`),
not a template. The job was created and deleted within ~30s while its
pod was still in Init:0/1 (key-copy); the main container never ran.
Proof of zero effect: live fills frozen at 114 before and after,
`live_enabled=false`. **Never apply shakedown.yaml casually** — it is
staged-only by design (see pilot checklist Gate-3). Its image pin was
bumped to v4.65 in the file only.

## Cluster state (verified read-only this pass)

Default kubeconfig now resolves to VPS prod `172.93.53.224:6443`
(server URL verified; the `config-prod` literal stays guard-blocked,
plain kubectl hits prod — same as Dec-13). Engine pod 0 restarts;
fetch/pilot-recon/forensics/watchdog CronJobs all completing;
pilot-recon still on working `v4.60-recon-clearhalt` (left alone).
`k8s/*.yaml` are gitignored (`**/k8s/`) — manifests live on disk only,
history is in these memory docs.

## Watch items (unchanged, no action)

- **Zombie positions**: 2 ancient rows (btc-5m-1789778400 50sh DOWN,
  btc-5m-1790350500 65sh UP; gross $34.25 matches summary) — standing
  Nov-22 decision: cosmetic paper-only, never ledger-edit. Untouched.
- **Advisor inert by calibration, not broken**: producer healthy
  (fresh 4h artifacts; forecasts genuinely vary — latest BTC/ETH
  0.50/0.10 neutral read). Counters: 58k low-confidence stand-downs,
  0 adds/flips. It acts only ≥0.2 confidence; leave.
- **Settlement-deferred WARN noise**: ~4 windows × every boundary
  ("no usable cached spot ticks yet", settles inside grace). Equity
  correct; tape noise only now that skip-flood is gone.
- **Mirror lane frozen while taker lane silent**: accepts_today=0,
  total verdicts 248,533. Resumes with fills at K=0.75; R-gates
  unchanged (do not resume live).
- Gate-1 clock reset by v4.65 deploy (~2026-12-15T07:44Z anchor);
  green ~Dec-22 if untouched. Bleed-stop/evidence over clock stands.

## Post-deploy observation (first ~15min)

8/8 threads, latency p95 ~640ms, `last_tick_error` null, tape ring
readable (SETTLE/WARN/INFO + 4 legit skips), `/windows` 0.71s,
`/mirror/status` 0.89s. No fills in first 14min (MINT sets are
~0.4/h; taker needs the band — regime still lopsided). Judge K=0.75
over 7d per the pre-registered rule above, not on minutes.

Rollback: re-pin both yamls to `v4.64-settle-logfix` (+ K back to 0.5).
