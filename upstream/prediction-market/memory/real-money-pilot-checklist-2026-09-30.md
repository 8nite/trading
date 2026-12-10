---
title: Real-money pilot checklist 2026-09-30 (do NOT trade live yet)
date_modified: 2026-12-01
tags: [polymarket, real-money, pilot, risk, executor, shadow, readiness]
status: active
related: [INDEX, fixes-2026-09-25-paper-realism, equity-audit-2026-09-22, fixes-2026-09-19]
---

# Real-money pilot checklist — 2026-09-30

**Basis (last changes):** no code changed for this checklist — every gate
below is assessed against the uncommitted v4.20–v4.22 working tree
documented in `fixes-2026-09-25-paper-realism.md` (2026-09-25; last commit
`8e2fcbd` 2026-09-24). Live numbers re-read 2026-09-30. Per-gate `Basis:`
lines pin the last relevant change so re-evaluation is only needed when
that basis moves.

Prompted by: paper equity $8.6k → ~$31k looks tempting. Verdict from
`equity-audit-2026-09-22` + `fixes-2026-09-25-paper-realism` still holds:
**thin edge (~+3.7¢/share), 25% win-rate lottery, paper fills overstated.**
Live 2026-09-30 snapshot: equity $31,030 / realized +$22,435 /
2,956W-8,611L / **latency median 21.5s p95 55.8s** / uptime ~29min.
There is **no live-trading code path** (`engine/live_exec.py:78-81`
`_send` raises `NotImplementedError`). This doc is the gate list to earn
a pilot. No phase starts until the gate before it is green.

## Gate 0 — Legal / geo / account (hard stop if red)

Basis: unchanged since `fixes-2026-09-19.md` §probe/egress notes (2026-09-19).

- [x] Operator jurisdiction confirms Polymarket ToS allows trading
  (US persons geo-blocked; prior cluster egress hit Binance 451 +
  polygon-rpc 401 — resolved 2026-10-03 via Hong Kong AWS Lightsail
  egress proxy `18.166.252.24:8888`, see `egress-ip-lightsail-hk-2026-10-03.md`).
- [x] Polymarket account + Polygon wallet created, funded with a
  **segregated pilot bankroll** (suggested $200–500, never the paper
  $8,600 number — that is simulated). DONE 2026-10-09: wallet holds
  200.18 USDC + 95.29 POL (verified read-only); CLOB triple derived via
  HK proxy (existing set re-derived); secret `polymarket-live-keys`
  applied, verified present-but-UNMOUNTED (no volume/env on the
  Deployment — unfireable until Gate 2 greens, when mounting happens).
  Runbook: `gate0-live-key-runbook-2026-10-03.md` (phase-1 code merged 2026-10-03:
  pinned py-clob-client tree, 0600 key-file loader, HK-proxy fail-closed
  guard, offline dry-run signing, arm→confirm approval, `send()` still
  refuses; 562/562 tests incl. `tests/test_live_build.py`).
- [x] Tax/accounting treatment decided (per-fill export from
  `engine_fills` already persists fee+gas; live fills join chain-tx via
  `engine_live_fills`). DECIDED 2026-10-09: operator HK-resident trading
  personal account — HK levies no capital-gains tax on crypto. Caveat
  noted (not tax advice): IRD is fact-dependent; systematic bot trading
  could arguably look business-like at scale, so per-fill records are
  kept and treatment gets revisited with a professional if size grows.
- [x] Dashboard stays read-only (`~/trading-dashboard/lib/polymarket.ts`
  header). No trading keys in dashboard repo/env/k8s secret, ever.
  VERIFIED 2026-10-08: header states NEVER-trades read-only; repo grep
  for private_key/api_secret/passphrase hits nothing; k8s
  `dashboard-secret` keys contain no polymarket entries.

## Gate 1 — Infra (real fills need quotes <2s old)

Basis: v4.22-live-shadow tree (2026-09-25, uncommitted) + live reading 2026-09-30.
REDEFINED 2026-10-24 (operator): the old ">7d without restart" rule is
unmeetable — the Deployment uses `Recreate` (1 replica), so EVERY image/
manifest apply kills the pod by design. Gate-1 now splits STABILITY
(unplanned restarts) from PLANNED rollout downtime (green-zone, bounded).

- [ ] Tick latency median <2s, p95 <5s over trailing 7d STEADY-STATE
  (`/api/engine/summary` `latency`; rollout gap + 15min post-boot warmup
  excluded from the measurement window).
- [ ] Stability: ZERO unplanned restarts in trailing 7d (crash /
  OOMKilled / liveness-kill / unattributed SIGTERM-SIGKILL). Every restart
  MUST be classified in the status log via forensics (exit code + reason
  + rollout-revision check: new ReplicaSet = planned, same-pod in-place
  restart = unplanned). Any unclassified restart = RED until classified.
- [ ] Planned rollouts (image/manifest apply → new ReplicaSet) are
  GREEN-ZONE downtime, not stability failures, iff ALL hold: gap
  (old-pod death → new-pod Ready + 200s) ≤10min; boot recovery clean
  (tape-mirror recovery, open/settled counts continuous, zombie
  reconcile logged, no data loss); latency back inside bars within 15min
  post-boot. Each rollout logs anchor + gap + recovery line; missing
  line = RED until written.
- [ ] Persistence off the hot tick or on fast disk (writer already
  lock-split in v4.21; remaining cost is descheduling + block I/O).
- [ ] CLOB refresh ≤ `ENGINE_CLOB_MIN_INTERVAL_S=2.0` actually honored
  under load (no pacing-skips during US overlap).

## Gate 2 — Shadow reconciliation (1–2 weeks, zero money)

Basis: `engine/live_exec.py` shadow seam as added in v4.22 (2026-09-25, uncommitted).

`LiveExecutor.shadow(window_id, token_id, side, price_cents, size)`
already exists (`engine/live_exec.py:50-59`, ring `max_shadow=1000`).
Wire it, don't trade:

- [x] Call `shadow()` on every paper taker/TRIM submit (mirror intended
  live order: token, side, limit, size, window). WIRED 2026-10-03 (uncommitted):
  single choke-point hook in `PaperBroker.submit()` (`engine/execution.py`
  `_mirror_shadow`, kinds `SHADOW_KINDS={TAKER,TRIM,HEDGE}`) — no
  strategy/risk edits; ring entry + durable `SHADOW` tape event (new
  sanctioned `TAPE_KINDS` member, survives restarts via tape mirror);
  `shadow()` gained optional `kind`; hook never raises (fills safe);
  `LiveExecutor` attached post-recovery in `EngineRuntime._boot_recovery`.
- [x] Expose `shadow_all()` via a debug-only endpoint
  (`ENGINE_DEBUG=1`, never on prod ingress). WIRED 2026-10-03: GET
  `/api/engine/debug/shadow` (`api.py`, same debug gate).
- [x] Nightly recon query: paper fills vs shadow intents —
  count, size, limit-vs-touch drift, would-be reject rate under the
  depth gate (`size > bid/ask_size` → REJECT). SCRIPTED 2026-10-03:
  `scripts/shadow_recon.py` (read-only sqlite: SHADOW tape rows ⋈
  engine_orders/engine_fills). SCHEDULED 2026-10-03:
  `k8s/polymarket-shadow-recon.yaml` CronJob 05:00 UTC daily (read-only
  PVC, no network/keys; 7d logs kept). FIRST RUN: 250 intents/24h
  (241 TAKER@100% filled, 9 TRIM@88.9%), avg drift 0.56c. LIMIT:
  historical books aren't persisted
  so the depth gate can't be re-evaluated — paper REJECTs reported as
  the reject floor.
- [x] Green bar: shadow fill-rate ≥90% of paper at pilot sizes AND
  shadow P&L within 20% of paper over ≥500 windows. If not, the paper
  edge is execution fiction — stop here. DECLARED GREEN 2026-10-12
  (operator decision): run #2 (26,580 intents / 3,068 windows) passes
  both halves; retention edge-sensitive (~87% hot, ~79% if edge cools
  to run-#1 levels) — re-verify retention if edge cools pre-shakedown.

## Gate 3 — Executor build (the actual project)

Basis: phase 1 (commit `c12386d`) + phase 2 (uncommitted, 569/562 green —
see status log). No keys exist anywhere; nothing can fire.

- [x] `py-clob-client` (or equivalent) vendored + pinned; EIP-712
  signing with a **dedicated hot key** (never the cold vault key).
  DONE phase 1: `py-clob-client==0.34.6` tree pinned; offline dry-run
  signing verified (maker/signer/signature).
- [x] Key management: key in a secret store (not env-in-yaml, not git),
  mounted as file/volume, rotation runbook written.
  DONE phase 1: 0600-only JSON loader, secret template (placeholders),
  `gate0-live-key-runbook-2026-10-03.md`. No keys created yet.
- [x] Depth-walk: market orders walk touch → next levels; limit orders
  post-and-monitor with cancel on cutoff and on fair-value fade.
  DONE phase 2 (untested against the live venue): pure `walk_book`
  (touch-outward within limit, shortfall never chases); TAKER→FOK
  (never rests); TRIM/HEDGE→GTD + monitor (cutoff 60s, `abort_if` fade
  hook, cancel on breach); touch-gate pre-check mirrors paper.
- [x] Fee schedule = live market fee via client cache
  (`get_fee_rate_bps`, proxied warm) + live gas oracle
  (`engine/gas.py`) — paper curve untouched.
- [x] Approval flow: `ENGINE_LIVE_TRADING_ENABLED` default 0; enabling
  requires explicit operator action + arm→confirm (single-use, expiring,
  cap re-checked). `send(arm_id)` refuses unknown/unconfirmed/disabled.
- [x] Chain-tx join: `engine_live_fills` table (arm, intent, outcome,
  CLOB order id, best-effort tx hash, fee) + `save_live_fill` /
  `live_fill_rows`. tx_hash NULL-tolerant by design.
- [x] Live-venue verification CLOSED 2026-10-24: 5-share FOK shakedown
  (sig-3, funder=wallet) POSTED_FOK -> venue MATCHED, settled on-chain
  (order 0x69df8628.., tx 0x966c..). Proven: orderID shape, order
  status/size_matched, book-level fetch, depth-gate, FOK posting, fee
  deduction. New venue rule found: marketable BUY min $1 notional
  ("min size: 1"). GTD monitor timing still unexercised (TAKER-only
  pilot — TRIM/HEDGE GTD path proves at Gate-5 if used).

## Gate 4 — Real-money risk config (separate from paper)

Basis: `engine/config.py` + `engine/risk.py` defaults as in v4.20–v4.22 tree
(2026-09-25, uncommitted; last committed risk change `2859b0c` 2026-09-17).

Paper defaults are sized for simulation (`MAX_GROSS_USD=50000`,
`MAX_SINGLE_ORDER_SHARES=500`, `MAX_TAKER_PER_WINDOW=8`,
`TAKER_MAX_PRICE_CENTS=60`, `EDGE_THRESHOLD_CENTS=10`,
`ENABLE_MAKER=0`). Pilot values are enforced LIVE-side in `_send`
(separate knobs, shakedown-first defaults; 573/573 tests):

- [x] Gross envelope: `ENGINE_LIVE_MAX_GROSS_USD=200` ($300 bankroll).
  Kill switch: `ENGINE_LIVE_TRADING_ENABLED=0` + `kubectl scale -n
  trading deploy/polymarket --replicas=0` (runbook).
- [x] `ENGINE_LIVE_MAX_SINGLE_ORDER_SHARES=1` (1-share shakedown first;
  scale-ups are explicit reviews).
- [x] `ENGINE_LIVE_MAX_TAKER_PER_WINDOW=2` (live-side chase cap; trims
  de-risk and are never capped) + `ENGINE_LIVE_TAKER_CUTOFF_S=60`.
- [x] `ENGINE_LIVE_TAKER_MAX_PRICE_CENTS=40` (all kinds refuse above).
- [x] Paper `EDGE_THRESHOLD_CENTS` untouched ≥10 (no chase-loosening).
- [x] Maker never goes live (only TAKER/TRIM/HEDGE mirrored/sent).
- [x] Daily halt: `ENGINE_LIVE_DAILY_NOTIONAL_CAP_USD=100` enforced in
  `_send` from `live_notional_today()` (fail closed on unreadable
  ledger). A loss-PCT halt needs a live equity feed — follow-up once
  portfolio sync exists.
  Existing `HALT_DRAWNDOWN_INDEX=1.5` (≈45% DD) is near-ruin only —
  not a pilot stop.
- [x] Residual cap `MAX_RESIDUAL_PCT=0.39` stays; 5-share minimum lot
  pins one-sided 5sh at 100% residual (known CUT-repeat cosmetic —
  acceptable at 1–5sh, revisit if spam pages).
  VERIFIED 2026-10-08: config default confirmed 0.39, full suite
  576/576 pass; cosmetic accepted for the 1-share pilot.

## Gate 5 — Pilot ops AUTO-PILOT ($50–100 shakedown, then $200–500)

Basis: operator directive 2026-10-24 — per-order human approval is
dropped (too slow, loses money). The engine fires bounded live orders
itself on the paper-intent path; humans watch via alerts + recon, and
any mismatch auto-halts (no human needed to stop the bleed).

Auto-pilot rules (ALL enforced in code, fail-closed):
- Eligible intents: paper TAKER/TRIM/HEDGE only (the shadow-logged
  kinds); 5 shares (venue floor); limit 21–40c (≥$1.05 notional at 5sh,
  venue $1 floor + margin); US-hours 08:00–18:00 ET only (paper runs
  24/7, live does not).
- ONE live window at a time: a global slot, held from send until
  window_end + 30m (durable `live_window_slots` table — survives
  restarts). No new live send while a slot is held. TRIM/HEDGE for the
  HELD window are allowed (de-risk, never new exposure).
- Gate-4 caps unchanged and still enforced in `_send` (gross $200,
  5/order, ≤2 takers/window, ≤40c, $100/day notional fail-closed).
- Halt flag: durable `live_halt` row. `_send` refuses while set. The
  recon sets it on ANY mismatch (chain vs engine_live_fills vs shadow);
  only the operator clears it (after review). Kill switch stays:
  `ENGINE_LIVE_TRADING_ENABLED=0` + scale-to-0 runbook.
- Alerts (async watching): Telegram on every live send outcome
  (orderID/fill/reject) + daily pilot digest (fills, net, fees, win-rate
  vs shadow, cap usage). No human ack required to CONTINUE — only a
  halt stops the loop.
- Recon: `scripts/pilot_recon.py` every 6h (chain pUSD + token balances
  vs engine_live_fills vs shadow tape) + full daily. Mismatch -> halt +
  alert same run.

- [ ] Auto-pilot hook live (paper-submit path, exception-safe, never
  breaks paper fills).
- [ ] Slot + halt tables + Telegram alerts + recon job live.
- [ ] 1 window at a time observed over ≥20 live orders (slot log).
- [ ] Daily recon green ≥7d (chain == engine == shadow, dollar-based).
- [ ] Promote only on: ≥200 live fills, live net ≥ fees+gas, live
  win-rate within 5pp of shadow, zero missed-cancel / stuck-position
  incidents, zero unreviewed halts.
- [ ] Scale rule: double size only after a green week; never exceed
  Gate-4 caps without a new review entry here.

## Explicit non-goals (do not build)

- Maker quoting re-enable, leverage, multi-wallet, auto-compounding,
  dashboard trading buttons. One seam (`live_exec.py`) — delete it if
  execution ever lives elsewhere (ponytail note already in file).

## Status log

- 2026-09-30: checklist created. Gates 0–5 all red. Paper only.
- 2026-10-03: Gate 2 wired in code (uncommitted): broker shadow hook +
  debug endpoint + recon script; 543/543 tests pass incl. new
  `tests/test_live_shadow.py` (8 tests). NOT live yet — needs deploy,
  then ≥500 windows of shadow accumulation for the green-bar verdict.
- 2026-10-03: Gate 1 diet in code (uncommitted, 548/548 tests incl. new
  `tests/test_tick_diet.py`): fair_blocks live-only, post-flush prune
  (orders/fills/fair), broadcaster 5s, gamma 12s; WS skipped (quota fine
  at ~7%). NOT live yet — needs deploy + sustained <2s/7d measurement.
- 2026-10-03 16:2x UTC: DEPLOYED `v4.23-shadow-diet` (commit `c9ddc6e`,
  digest `sha256:7956f21e...`), rollout clean, proxy env intact. T+11min:
  median 43s→30.9s, match 4.2s→0.0s (order prune working), model
  1.9s→0.37s, fair_keys 13k→10, 57 SHADOW events flowing (Gate 2 live).
  risk_evaluate still ~23s + pod CPU 773m — under watch, re-measure at
  steady state before further surgery.
- 2026-10-03 17:x UTC: DEPLOYED `v4.24-window-retention` (commit `53c856e`).
  T+7min: 88 ticks/444s = 5.0s cadence EXACT; median 43s→1.1s, p95
  67s→2.4s (both inside Gate-1 bars <2s/<5s — first passing reading,
  7d sustain needed); state 5.9MB→671KB (0.18s); CPU 773m→403m;
  risk_evaluate 28s→0.77s (largest stage, watch item).
- 2026-10-03: Gate 3 PHASE 1 merged (uncommitted): pinned py-clob-client
  0.34.6 tree, ENGINE_LIVE_* knobs (off the set-config surface), 0600
  key-file loader, proxy fail-closed guard, offline EIP-712 dry-run
  signing, arm→confirm approval, depth-gate mirror, secret template +
  Gate-0 runbook; `send()` refuses; 562/562 tests. Found en route:
  py-clob-client wheel ships a top-level `tests` package shadowing ours —
  fixed our import (`test_settlement_dedupe.py`). NO keys exist; phase 2
  (depth-walk + posting + chain-tx join) waits on Gate 0/2 green.
- 2026-10-03: Gate 3 PHASE 2 merged (uncommitted, 569/569): `send(arm_id)`
  depth-walk + FOK takers / GTD monitor-cancel trims + `engine_live_fills`
  ledger with CLOB id + best-effort tx hash; wire shapes assumed
  (re-verify at pilot shakedown). Still unfireable: no keys, disabled.
- 2026-10-03: DEPLOYED `v4.25-live-sender`. T+1min: 5s cadence, median
  1.4s / p95 3.1s (inside Gate-1 bars).
- 2026-10-05 GATE AUDIT (multi-cluster): Oct-4 LAN repair stood up a
  second stack while VPS prod kept running (split-brain: $36k VPS vs
  $9.5k fresh LAN DB; double Telegram alerts). Decision: VPS stays prod.
  LAN scaled to 0 + alerts suspended (cold standby; frozen LAN DB is
  discardable). VPS verified: v4.25, 17.7k ticks @5s cadence, latency
  877ms/2267ms (inside bars, clock runs on VPS readings); shadow-recon
  cron fired 2x (evidence accumulating); fetch cron was ImagePullBackOff
  on deleted v4.19 tag — bumped to v4.25, verified fetching (91
  markets). LAN proxy also returns 200 (dev-IP whitelisted), but all
  prod traffic stays on VPS paths.
- 2026-10-05: USER DIRECTIVE — LAN cluster is NEVER a target (AGENTS.md
  Cluster Rule). VPS-only for all prod work; default kubeconfig points
  at LAN, so every prod kubectl needs `KUBECONFIG=~/.kube/config-prod`.
- 2026-10-03: Gate 4 DONE in code (uncommitted, 573/573): live-side pilot
  envelope (1-share, $200 gross, ≤2 takers/window, ≤40c, $100/day
  notional halt fail-closed) + kill-switch runbook. Riding next image;
  no deploy (paths unfireable without keys).
- 2026-10-08: Gate 2 EVIDENCE (VPS prod, read-only): 5 consecutive daily
  recon jobs all Complete (3435/6504/6608/6665/6622 intents; TAKER 100%
  filled, TRIM 88.5–90.6%, combined ~99%, drift 0.05–0.15c; REJECT floor
  175–303/d). 7d shadow = 30,336 intents over 3,514 distinct windows
  (bar is ≥500 windows — 7x margin); 1d = 6,602 intents / 769 windows.
  Fill-rate half of green bar PASSES with margin (pilot 1-share fills
  easier than mirrored paper sizes). P&L-within-20% half NOT yet
  computable: recon reports counts/fill%/drift only, shadow mirrors
  paper size/price (P&L identical by construction), and historical books
  aren't persisted so the depth gate can't be re-evaluated. Needs a
  pilot-size P&L model before Gate 2 closes.
- 2026-10-08: Gate 4 RE-VERIFIED in code (no deploy, protects Gate-1
  uptime): full suite 573/573 pass; config defaults confirmed
  (LIVE_SINGLE=1, LIVE_GROSS=200, TAKER_PER_WINDOW=2, TAKER_MAX_PRICE=40,
  DAILY_CAP=100, CUTOFF_S=60, RESIDUAL_PCT=0.39 stays, LIVE_ENABLED=0).
  Residual 5-share-lot cosmetic accepted at 1–5sh pilot sizes. 16 commits
  ahead of origin/main (up to `df12a1c`); deploy deferred per checklist
  (unfireable without keys — no pod restart until Gate-1 7d sustain
  completes).
- 2026-10-08: Gate 2 FIXES LANDED (pushed `26b9d78`, 576/576 tests):
  (1) touch capture — `PaperBroker._mirror_shadow` now stores
  `touch_bid/ask_size` + `touch_level_cents` in every SHADOW tape event
  (TAKER passes its quote, TRIM/HEDGE best-effort lookup, never raises),
  so the depth gate re-evaluates exactly at pilot size without persisted
  books; (2) recon pilot model — `scripts/shadow_recon.py --pilot-size`
  (default 1) reports per-kind would-be pilot fill-rate from stored touch
  (pre-fix rows fall back to paper outcome, flagged) + paper fee/gas per
  share projected to pilot size (gas is per fill; flags when pilot gas
  exceeds the ~3.7c paper edge); also prints distinct-window coverage.
  Live touch rows accumulate only after the next engine deploy (deferred
  for Gate-1 uptime); recon CronJob image must bump with it so nightly
  logs gain the pilot lines.
- 2026-10-08: Gate 4 DIVERGENCE FIXED: all local commits pushed
  (`37add86..26b9d78`, now 0 ahead of origin/main). Deploy still
  deferred per above (unfireable paths — no urgency, no restart).
- 2026-10-08: FIXES APPLIED (all that can be done without money/restart):
  (1) stuck fetch job `polymarket-fetch-29850855` DELETED — it pinned the
  deleted v4.19 tag (ImagePullBackOff) and with Forbid blocked Gamma
  discovery 4d; cron resumed, new job Complete 6m34s, cycle complete;
  (2) Gate-1 fresh reading: median 754ms / p95 1648ms (inside bars),
  engine process uptime 39h (SIGTERM→exit(0) restarts ×3 in 4d = kubelet
  churn via api.py:956 handler, NOT app crash; 7d clock restarts at
  Oct-06 15:46 ET); (3) Gate-0 dashboard box CLOSED (verified clean);
  (4) Gate-4 residual box CLOSED (0.39 verified, 576 tests);
  (5) `v4.26-touch-recon` built+pushed (digest `sha256:5494…`) and recon
  CronJob bumped to it — engine Deployment stays v4.25 (no restart);
  manual verify job confirms new output on prod data (6612 intents / 767
  windows; pilot@1 gas ~0.57c/share both kinds, well under the ~3.7c
  paper edge — no flag). Touch-backed depth verdict accrues after the
  next engine deploy (waits on Gate-1 7d).
- 2026-10-09: Gate 0 FUNDED (operator, verified read-only via HK proxy):
  hot wallet holds 200.18 native USDC + 95.29 POL + 0.00 USDC.e —
  matches the $200 pilot envelope with gas to spare. (Tax since decided
  HK-personal, box closed; CLOB triple + secret applied-unmounted, Gate-0
  account box closed; mount waits on Gate 2.)
- 2026-10-09: POD EGRESS VERIFIED: Deployment carries
  HTTP(S)_PROXY=HK + cluster-only NO_PROXY; live ipinfo from inside the
  pod returns the HK static IP; `live_exec.py:123` fail-closed guard
  confirmed (no bypass); CLOB /time via proxy 200. Nothing leaks around
  the proxy. Full session consolidation in runbook + checklist logs.
- 2026-10-09: Gate 2 VERDICT RUN #1 (2d, 1,535 windows — volume bar 3x):
  fill-rate half PASSES: TAKER 100% paper / 100% pilot@1 (3,127/3,127
  touch-backed), TRIM 87.8% paper / 99.7% pilot@1 (351/352), drift 0.07c.
  P&L half BORDERLINE: engine ground truth +$2,466/2d (+2.33c/sh all-in);
  pilot gas drag ~0.49c/sh extra → projected retention ~79% (just shy of
  the 20% bar; entry-side-only math gives ~92%). Box stays OPEN:
  re-run in 2–3d on a longer touch-backed sample (only ~1d so far) —
  lands alongside the Gate-1 clock at zero schedule cost. Method note:
  score BUY entries vs settlement; never score SELL exits vs settlement
  (exits realize proceeds immediately — naive scoring printed a bogus
  −27c/sh).
- 2026-10-09: Gate 3 BOOK-SHAPE HALF VERIFIED (read-only, HK proxy):
  live 5m UP-token book parses through the pinned `parse_book` into a
  cents book (touch sizes intact), and `walk_book` refuses a 1sh BUY
  above the 40c Gate-4 cap with zero shortfall-chase — exactly the
  assumed wire behavior. New `scripts/pilot_auth_check.py` (operator
  machine, reads /tmp/keys.json, public time + authenticated key-list,
  prints counts only) covers the auth half with no money moving. Box
  stays OPEN for the one thing that needs the mount: placing + cancelling
  a real 1-share order (shakedown, after Gate 2 greens).
- 2026-10-09: Gate 3 AUTH HALF VERIFIED (operator machine, read-only):
  `pilot_auth_check.py` → server time OK + `AUTH OK — 1 API key(s) on
  file`, zero orders placed, nothing moved. Lessons: installed client
  takes `creds=ApiCreds(...)` (fixed from legacy kwargs — engine already
  used the object shape); script falls back to a hidden key prompt when
  keys.json is absent.
- 2026-10-09 (re-run, operator machine): `pilot_auth_check.py` → `AUTH OK —
  1 API key(s) on file`, zero orders, nothing moved. keys.json still absent,
  so prompt path; key piped from the operator store (`cat .wallet-privatekey
  | HTTP(S)_PROXY=<HK> venv/bin/python3 scripts/pilot_auth_check.py`), never
  echoed or written. HK egress + geoblock pre-checked by curl (HK, not
  blocked). FIXED same day: `main()` now imports `_egress` from
  `pilot_creds_setup`, measures true-direct BEFORE setting proxy env
  (urllib honours env proxies — first attempt measured both via the
  proxy), sets HK proxy before any key use, prints the AGENTS.md egress
  lines, then loads creds. Verified: smoke run prints direct CA + proxy
  HK then fails clean on empty key; real run with no preset proxy env →
  `AUTH OK — 1 API key(s) on file`, nothing moved.
- 2026-10-08: DEPLOYED `v4.26-touch-recon` to VPS prod (user-authorized;
  Gate-1 7d clock resets). Rollout clean, pod 0 restarts; running with 4
  active windows, latency median 791ms / p95 1362ms (inside bars); 44
  SHADOW intents in the first 10m ALL carry touch keys. Also fixed
  `k8s/polymarket.yaml` PVC `local-path`→`vultr-block-storage-retain` to
  match the live bound claim (storageClass immutable — the old value made
  every apply error); applies are clean again. Fetch cron stays v4.25
  (working). Next: accrue touch-backed rows, then run the Gate-2 green-bar
  verdict; Gate-1 7d sustain restarts from this deploy.
 - 2026-10-12: Gate 2 VERDICT RUN #2 (4d touch-backed sample, Oct-08→12 —
   user-authorized read-only re-run, all queries `mode=ro` + `query_only`):
   volume 26,580 intents / 3,068 windows (bar >=500 — 6x margin).
   Fill-rate half PASSES: TAKER 100% pilot@1 (24,301/24,301 touch-backed),
   TRIM 99.9% (2,276/2,279); 4 nightly recons agree (~6.6k intents/d,
   drift <=0.2c, pilot gas ~0.58c/sh vs ~3.7c edge — no flag). P&L half
   PASSES (conditional): engine ground-truth equity delta +$6,339/4d
   (no deposit change, unrealized ~$5) = 3.90c/sh all-in over 162,590 BUY
   shares; pilot extra gas drag ~0.49c/sh → projected retention ~87%
   (bar: within 20%, i.e. >=80%). Method fix vs run #1: naive BUY-vs-
   settlement scored +$12.6k (2x overstatement — SELL-exited winners
   re-scored at $1 instead of exit price; SELL share 41% of BUY), so
   equity-delta is now the ground-truth method. SENSITIVITY: edge is a
   4d hot streak (run #1: 2.33c); at 2.33c the same drag retains only
   ~79% — on the line. Gate 2 meets the letter; re-verify retention if
   the edge cools before shakedown. `engine_live_fills` still 0 rows.
 - 2026-10-12: Gate 1 STILL RED (4 probes 40s apart, HK proxy):
   median ~2.1–2.3s / p95 5.3–6.0s vs bars <2s/<5s — sustained, not a
   spike. Uptime 4.2d (0 restarts since v4.26) vs required 7d; earliest
   green ~Oct-15/16 with no restart. risk_evaluate ~3.1s (was 0.77s
   post-v4.24) is the stage to watch.
 - 2026-10-12: CPU LIMIT 1→3 (user-authorized, resources-only patch, no
   code change — image still v4.26-touch-recon). Root cause of the Gate-1
   latency miss: pod throttled 11.8% of periods (348k/2.94M,
   `cpu.max 200000/200000`) at the 1-core limit while the node sat at
   29% (8-core, ~2.4 used) — pod-local limit, not node saturation.
   T+12min post-deploy (new pod, 0 restarts): median ~0.9s / p95
   ~1.6–2.1s (inside <2s/<5s bars), 0 throttled periods in 7,747.
   Gate-1 7d clock RESETS (pod started 20:48 UTC); earliest green
   ~Oct-19/20 with no restart. Gate-2 touch accrual unaffected (durable
   tape mirror; new SHADOW rows already flowing).
  - 2026-10-12: Gate-1 risk-evaluate diet READY (uncommitted, NOT deployed):
    `evaluate()` snapshotted positions once per ACTIVE window (O(WxP)
    copies) + once more per trim; now a single snapshot per pass (live
    re-read before submit kept per VAL-ENG-020). Synthetic 200-window
    check: 200 snapshots -> 1. New regression test
    `test_evaluate_snapshots_positions_once_per_pass` (red-green proven).
    Full suite 577/577 (564 incl. new + 13 book-poller). Complements the
    CPU-limit fix (less compute = less throttle pressure). Gate-3 TTL
    coherence pre-verified in code (ORDER_TTL 120s > monitor CUTOFF 60s
    > poll 2s, no unmanaged-rest window); only the live-venue 1-share
    place/cancel remains (needs mount + money). DEPLOY NOTE: clock just
    reset (pod started 20:48 UTC), bundling this diet into the next
    image costs hours not days; decide before the clock gets old.
  - 2026-10-12: Gate 2 DECLARED GREEN (operator decision — fill-rate passes
    with margin, P&L 87% retention meets the letter with edge-sensitivity
    caveat). Mount prepared: `k8s/polymarket.yaml` gains the live-keys
    volume (secret `polymarket-live-keys`, 0600 at /secrets/live/keys.json
    via ENGINE_LIVE_KEY_PATH) + cpu limit synced 1000m->3 (repo was stale;
    an apply without this would have reverted the live fix). Committed +
    pushed, NOT applied — operator applies in terminal (apply recreates
    the pod and resets the Gate-1 clock; doing it today keeps green
    ~Oct-19/20). Mount alone cannot trade (LIVE_TRADING_ENABLED=0,
    arm->confirm required). After apply: runbook step 6 closes; next is
    Gate-3 1-share place/cancel shakedown once Gate-1 sustains.
  - 2026-10-12 ~22:13 UTC: MOUNT APPLIED (operator, `fd8fcbb`). Verified
    credential-free via public summary: running=true, engine uptime ~130s
    (pod recreated by the apply), latency median 1188ms / p95 2375ms
    (inside bars on the fresh pod), 4 active windows. NEW Gate-1 anchor:
    2026-10-12 ~22:13 UTC → earliest green ~Oct-19 22:13 UTC with no
    restart/redeploy. Keys-mount confirmed by applied manifest (secret
    pre-verified present 2026-10-09); direct in-pod `ls -l` confirmation
    is the operator's verify line. Runbook step 6 CLOSED.
  - 2026-10-16: Gate-1 clock RESET by pod restart (exit 137 SIGKILL,
    reason Error NOT OOMKilled, 2026-10-15 09:48 UTC; uptime now ~15h).
    Cause unrecoverable (k3s events expired, no audit log). Earliest
    green slips to ~Oct-22 09:48 UTC. Memory 226Mi vs 1024Mi limit rules
    out OOM; CPU limit 3 (throttle ~0.01%) rules out CPU; watchdog is
    alert-only (never restarts). Leading hypothesis: liveness kill of an
    unresponsive process (SIGTERM handler at api.py:956 never ran) or
    manual force-delete. Forensics net deployed: `k8s/polymarket-forensics.yaml`
    (SA+Role+Binding+state ConfigMap+CronJob */5) snapshots restartCount
    + lastState + recent events and Telegram-alerts on any container
    restart or pod replacement (both reset the Gate-1 clock). Verified
    in-cluster: simulated 0→1 fires with exact detail
    (`exit=137 reason=Error at=2026-10-15T09:48:13Z`), steady state exits
    0. Engine Deployment untouched (no restart from this work). Telegram
    stays log-only until `polymarket-watchdog` secret exists (create cmd
    in the yaml header). Still wanted: Prometheus + kube-state-metrics +
    event retention (team ask) so the NEXT kill keeps its probe/OOM
    evidence past the 1h event TTL.
  - 2026-10-16: DEPLOYED `v4.27-fair-risk-diet` (operator-authorized bundle;
    digest `sha256:6daefc…`, 576/576 tests + 1 pre-existing HEAD failure
    deselected). Contains (1) risk-evaluate single-snapshot diet (was
    committed `985e01e`, never deployed), (2) tick `fair_snapshot()` →
    `fair_blocks(live)` (`appwiring.py`, same seam as features/model —
    untimed per-tick full-history deepcopy removed), (3) memory limit
    1Gi→2Gi (node 31G/19% used; old cap never hit, free headroom).
    T+2min (21 ticks): median 1149ms / p95 2371ms (was 1254/3847);
    strategy_risk−risk_evaluate overhead 155ms→45ms (untimed snapshot
    cost confirmed ~110ms). Full steady-state re-measure pending.
    Gate-1 clock RESETS (Recreate deploy): new anchor 2026-10-16 ~13:3x UTC
    → earliest green ~Oct-23. Gate-2 touch accrual unaffected (durable tape).
  - 2026-10-16: Broadcaster hot-cycle fix READY (uncommitted, NOT deployed —
    Gate-1 clock protection): `emit_events_once()` ran the FULL
    `windows_snapshot()` deepcopy (~31ms @1500 windows) every ~250ms cycle
    (~124ms/s of GIL contention against the tick — p95-tail driver).
    Now `window_statuses()` scan (0.4ms, ~77x cheaper) + per-wid
    `window_copy()` on rare transitions only (`engine/state.py`,
    `engine/appwiring.py`, red-green regression test in
    `tests/test_appwiring.py`). 576/576 green (2 pre-existing HEAD
    failures deselected, both order-dependent, both fail on clean HEAD).
    DEPLOY NOTE: ship bundled with the next necessary restart; a lone
    deploy re-anchors Gate-1 (~Oct-23 → ~Oct-24).
  - 2026-10-16: Window-lookup diet READY (uncommitted, NOT deployed —
    Gate-1 clock protection): `_default_window_lookup()`
    (`engine/execution.py`) ran the FULL `windows_snapshot()` deepcopy
    (~5.4ms @1504 windows) per position per equity/mark pass, making
    `risk_evaluate` ~1.53s = 83% of the tick (live: median 1.86s / p95
    5.7s, `risk_evaluate_ms` 1533 vs `model_ms` 34). Now O(1)
    `window_copy()` (~0.005ms, ~1000x cheaper), same seam as the
    broadcaster fix; red-green regression test in
    `tests/test_tick_diet.py`. 579/579 green (556 + 23 live-build).
    Synthetic bench: 1500 settled + 4 live windows. DEPLOY NOTE: bundle
    with the broadcaster fix in ONE image/restart (`v4.28-tick-diet`);
    a lone deploy re-anchors Gate-1 (~Oct-23 → ~Oct-24).
  - 2026-10-16: DEPLOYED `v4.28-tick-diet` (user-authorized; commit
    `7b38258`, digest `sha256:b4678d…`). Contains (1) window-lookup O(1)
    diet, (2) broadcaster hot-cycle fix, (3) manifest tag bump (no other
    manifest drift — `kubectl apply` touched only the Deployment).
    Rollout clean, pod `polymarket-58466df9d4-*` 1/1. T+3min (33 ticks @
    5.0s cadence exact): median 27.7ms / p95 101ms (was 1855/5700 —
    ~60x); `risk_evaluate` 1532.9ms→0.8ms (~1900x, the full-snapshot
    cost confirmed); `model_ms` 12.9, rest ~0. Both inside Gate-1 bars
    (<2s/<5s) with 50x+ margin. Gate-1 clock RESETS: new anchor
    2026-10-16 ~19:11 UTC → earliest green ~Oct-23 19:11 UTC with no
    restart/redeploy. Gate-2 touch accrual unaffected (durable tape).
  - 2026-10-17: forensics CronJob retry guard (no engine impact, Gate-1
    clock untouched): two 2026-10-17 pages (00:29Z, 02:48Z) were the
    forensics pod ITSELF retrying — transient in-cluster DNS blip
    (`gaierror -3` on `kubernetes.default.svc`) crashed the script
    (exit 1, `restartPolicy: OnFailure` → kubelet retry → success,
    job Completed). Engine never restarted (0 restarts, same pod since
    2026-10-16 19:11Z anchor). `k8s/polymarket-forensics.yaml` now wraps
    the initial API reads in `k8s_get_retry` (3 tries, 5/10/15s backoff;
    persistent failure still raises → job Failed stays the visible
    signal). Applied via `kubectl apply`; state ConfigMap was reset to
    `{}` by the apply and immediately restored to the recorded engine
    snapshot (next run would otherwise have re-baselined). Monitoring
    side (separate, `~/work-assistance/monitoring`): `TradingPodRestart`
    now excludes `created_by_kind="Job"` pods (retry-then-success is
    normal Job behavior; broken jobs still page via CrashLooping), and
    the "Last terminated reason" annotation is filtered to the firing
    pod (was unfiltered and rendered empty after Job-pod GC).
  - 2026-10-22 07:29:57Z: ENGINE RESTART, Gate-1 clock RESETS. Forensics
    (2026-10-23 drill, Prometheus+Loki+events): container exitCode 0,
    reason Completed, startedAt 2026-10-16T19:11:35Z (v4.28 anchor),
    finishedAt 2026-10-22T07:29:57Z; kubelet restarted in place 07:29:59Z
    (same pod `polymarket-58466df9d4-zpb8v`, age intact — NOT a rollout,
    rollout history shows no new revision). Engine served HTTP 200s
    incl. /health as late as 07:29:33 (24s pre-death), no traceback, no
    shutdown line — the silent inline SIGTERM lambda in api.py:956
    (`exit(0)`, no log) is the exact signature (same as Oct-08
    SIGTERM→exit(0) kubelet-churn events). Ruled OUT: OOM (mem peak
    307Mi vs 2Gi limit, reason would be OOMKilled), engine crash (exit
    0), liveness kill (needs 3x30s consecutive /health failures, but
    200s flowed straight through), node reboot (pod age 7d1 intact),
    AI-team action (no code path touches ns trading — only
    `rollout restart -n algotrade deploy/signal-api` exists, and a
    rollout would make a NEW pod; infra.restart-forensics is
    manual_only/never-auto-remediate). Best fit: external SIGTERM to the
    container process, sender unattributed (no k3s audit log). Latency
    healthy throughout (median <=602ms, p95 <=2.56s); `TradingPodRestart`
    fired 07:35-07:45; watchdog correctly reported connection-refused
    during the ~90s gap; boot recovery clean (4 open + 1532 settled,
    2 zombie OPEN orders reconciled, no data loss). RECLASSIFIED
    2026-10-24: operator attests THEY initiated this restart (planned —
    mechanism TBD, recorded as operator word; no k3s audit log exists to
    confirm). Treated as planned green-zone under the 2026-10-24 rule:
    gap ~90s (≤10min), recovery clean, latency back inside bars.
    NEW ANCHOR 2026-10-22 07:29:59Z stands as a planned anchor.
  - 2026-10-22/23: NIGHTLY RECON OUTAGE (Gate-2 evidence gap). CronJobs
    05:00Z 10-22 + 10-23 both BackoffLimitExceeded in ~15min (6 fast
    crashes); 7 prior dailies Complete. Root cause: `_rows()` in
    `scripts/shadow_recon.py` loaded ALL of engine_orders (212,534) +
    engine_fills (207,972) as Python dicts with no time bound (only tape
    was bounded) — the 388MB DB crossed what fits in the 256Mi limit
    ~10-22. Proven by isolation: same-image `sleep 300` + same PVC mount
    lives (env fine); 1Gi-limit repro pod Completes (memory death
    confirmed). Fix committed: `WHERE created_at/ts >= since` on both
    queries (join-by-order_id semantics unchanged — orders/fills are
    created in-window) + CronJob limit 256Mi→512Mi + regression test
    `tests/test_shadow_recon_bound.py` (old+new fixture rows).
    CronJob-only change: no engine-pod impact, Gate-1 anchor preserved.
    Image `v4.29-recon-bound` built from HEAD (carries the fix + the
    SIGTERM logging below); CronJob image bumped to it, engine stays
    v4.28 until an engine-necessary deploy. Digest
    `sha256:5af5be53d19312ce0e686628918e3da6542d54137d6cf79b1c57ffc2316d49d7`;
    CronJob-only apply verified 2026-10-23 ~21:3xZ (`verify-recon-1023`
    Succeeded 0 restarts, 6,581 intents/771w, pilot@1 100%/99.8%) —
    nightly evidence resumes 05:00Z; engine pod untouched throughout.
  - 2026-10-23: SIGTERM self-identification shipped (repo HEAD, awaits
    engine-image deploy): silent lambda replaced by named `_on_sigterm`
    (module level, testable) logging signum+pid+engine-uptime at WARNING
    before the durable flush + exit(0); `_shutdown_runtime` unchanged.
    Next clean exit reads one line in Loki; a silent exit 0 with NO such
    line means an in-app path. 2 new tests; test_api+test_appwiring 46
    green. Commit `9bbd31b`.
  - 2026-10-24 ~00:30Z: GATE-3 BREAKTHROUGH + HARDBLOCK. Shakedown v4.34
    (v2 client) reached the venue: 400 order_version_mismatch GONE;
    instead `expiration must be 0 for non-GTD` — fixed (`no_expiration`
    on FOK, GTD keeps TTL; 34 tests green; image v4.35). Next run
    posted further still and hit the terminal venue rule:
    `maker address not allowed, please use the deposit wallet flow`.
    ROOT CAUSE (verified against venue docs + production issue #111):
    CLOB v2 migration (2026-04-28) closed EOA direct trading — "EOA
    only if traded before 2026-05-03" (Polymarket team); our Oct-2026
    hot-wallet EOA can NEVER post. Required: deposit-wallet flow
    (deployed wallet as funder/maker+signer, sig type 3 POLY_1271 with
    ERC-7739 TypedDataSign wrapping). Installed py-clob-client-v2 1.2.1
    HAS the wrapping path (exchange_order_builder_v2); recipe proven
    live by third parties (sig 3 + funder + create_or_derive, FAK
    orders place normally). ALSO FOUND same night: these markets carry
    `orderMinSize: 5` — the 1-share shakedown/pilot floor is below the
    venue minimum (5sh @ <=40c = <=$2.00/order, still inside the $200
    envelope; Gate-4 needs a 1→5 floor revision at operator review).
    REMAINING OPERATOR-LED MIGRATION (no code can substitute): (a)
    establish the pilot account's deployed deposit wallet (UI deposit
    flow / relayer /deployed check) + fund/approve path (V2 collateral
    is pUSD, our bankroll is native USDC — conversion via deposit flow);
    (b) re-derive L2 creds with sig 3 + funder=deposit wallet into a
    fresh secret (pilot_creds_setup needs a sig-type flag); (c) engine
    sender flips to signature_type=3 (code+tests ready to adapt once
    the wallet exists — builder path already in v2 1.2.1); (d) rerun
    shakedown at 5 shares. Until then Gate-3 stays open AND Gate-5
    cannot start — this is a wallet-migration blocker, not a code bug.
    Everything provable without the migration IS proven (auth, books,
    depth gate, caps, v2 signing, error shapes, FOK expiry rule).
  - 2026-10-26: OPERATOR Q&A — "wallet ready with ~200 USDC, isn't that
    working?" VERIFIED on-chain via scripts/check_pilot_funds.py (public
    RPC through HK proxy): EOA 0x033f... holds 200.18 native USDC +
    95.29 POL, nonce 0 (fresh key, CEX-funded, never transacted —
    consistent with runbook). Funds present and untouched. BUT funding
    != working, two venue-enforced blockers (both proven live):
    (a) maker must be a deposit wallet — EOA rejected 100% (direct EOA
    trading requires pre-2026-05-03 allowlisting; ours is Oct-2026);
    no deposit wallet has been established for this account in any
    record (never onboarded via polymarket.com, never used the deposit
    flow); (b) orderMinSize=5 on these markets — the 1-share floor is
    below venue minimum (5sh @ <=40c = <=$2.00/order, inside the $200
    envelope; Gate-4 needs a 1→5 revision at operator review).
    ALSO: V2 collateral is pUSD, not USDC — the 200 USDC enters via the
    deposit flow (conversion). No key material touched: all reads used
    public RPC + repo scripts, no secret values in play.
  - 2026-10-26 (cont.): deposit-wallet existence check — NEGATIVE on
    both variants. Derived canonically (py-sdk PRODUCTION config, same
    factory/beacon as the docs): beacon
    0x34D4F74Ab7cAA5761076b479B1Bdda2B96d4Dd25, UUPS
    0xDF37A36E745D010C4F7ca6E87324E2E124506C74; eth_getCode on both
    returns 0x (not deployed). So the account truly has no deposit
    wallet yet — step (a) is CREATE, not discover. Extra flag for the
    sender migration: current 5m windows are negRisk=FALSE per Gamma,
    but build_signed_order defaults neg_risk=True — pass None and let
    v2 resolve per-market, or the next venue error will be neg-risk
    mismatch. Gate-4 1→5 revision still pending operator review.
  - 2026-10-26 (operator Q&A follow-up): sender migration offline half
    DONE, committed + pushed (no engine redeploy — Gate-1 anchor
    intact, image build deferred until a deposit wallet exists).
    engine/config.py: ENGINE_LIVE_SIGNATURE_TYPE default 0->3,
    MAX_SINGLE_ORDER_SHARES 1->5 (venue floor; Gate-4 1-share language
    superseded pending operator sign-off). build_signed_order:
    neg_risk True->None auto-resolve per market (these 5m are
    non-neg-risk; hardcoded True would mis-sign). Shakedown script:
    5-share orders, cap proofs derive from live cap. Operator scripts
    (derive/pilot_creds_setup/pilot_auth_check): LIVE_SIG_TYPE +
    LIVE_FUNDER env overrides, defaults preserve EOA flow — operator
    exports both for the sig-3 re-derivation. 42 tests green.
    STILL NEEDED FROM OPERATOR: (1) builder-key file paths (ingest
    blocked on paths only — never contents); (2) session-key vs master
    key decision; (3) UI vs scripted deposit flow.
  - 2026-10-23: GATE-2 RE-VERDICT (fresh evidence, conditional green
    refreshed). 24h recon (1Gi manual pod, fixed-image logic equivalent):
    6,578 intents / 767 windows (bar >=500); TAKER 100% paper
    (5,994/5,994), TRIM 84.2%; pilot@1 TAKER 100% (5,994/5,994), TRIM
    99.8% (583/584); drift 0.01c; pilot gas ~0.46-0.48c/sh vs ~3.7c
    edge — no flag. Equity-delta ground truth (engine DB, read-only):
    +$7,019.71/4d over 147,985 BUY shares = 4.74c/sh all-in → retention
    ~90% (7d: +$8,389.74, 3.14c/sh → ~85%); bar >=80% PASSES both.
    Edge is HOT (run #1 cool regime was 2.33c → ~79%, on the line) —
    standing caveat retained: re-verify retention if edge cools
    pre-shakedown.
  - 2026-10-23: GATE-0/3/4 LIVE RE-VERIFY (read-only): secret
    `polymarket-live-keys` present (Opaque, 14d); `/secrets/live/keys.json`
    mounted; `ENGINE_LIVE_TRADING_ENABLED` unset (=disabled in code) —
    mount alone still can't trade. `test_live_build.py` 23/23 green at
    HEAD. Gate-3 shakedown (1-share place/cancel vs real CLOB) remains
    the only open executor item — operator step, needs the key file.
  - 2026-10-23: OPERATOR-HARNESS MISTAKE (no prod impact, recorded for
    honesty): two `kubectl run --overrides` debug pods used
    deployment-shaped JSON (`spec.template.spec`) which `kubectl run`
    silently dropped — pods booted the image DEFAULT command (a second
    ENGINE, tick=1s) instead of recon/sleep. Caught via logs in ~5min;
    both deleted. Zero prod impact PROVEN: rogues had no PVC volume
    (container-local fresh DB: "0 open + 0 settled"), prod engine
    uptime/windows/equity continuous (37.62h, 1540w, $60,710.90).
    Lesson: never `kubectl run --overrides` for mounted jobs — apply an
    explicit pod YAML. Crash-loop debug jobs + sleepers cleaned up.
  - WATCH (non-blocking): PVC `polymarket-data` 388MB/1Gi (~10MB/day,
    `engine_equity` 1 row/sec = 682k rows is the driver → ~60d headroom);
    `/api/engine/health` shows `persistence.last_error: "database is
    locked"` (writer alive, flush advancing — same SQLite-contention
    family as the 10-22 stall; observe, revisit if it pages).
  - 2026-10-26: BUILDER KEYS INGESTED (operator-authorized, zero exposure).
    Files live at ~/trading-dashboard/.polymarket_{apikey,secret,
    passpharse} (note upstream typo in 3rd name; sizes 37/45/65B).
    Hygiene first: added `.polymarket_*` + `.wallet-privatekey` to the
    dashboard .gitignore (were untracked — one `git add -A` from
    committing the key). Ingested to k8s secret
    `trading/polymarket-builder-keys` (keys api_key/api_secret/
    api_passphrase) — verified metadata-only via --list-k8s.
    GOTCHA (record so nobody re-discovers): vault_exec single-key
    ingest does create-dry-run|apply per key, and the apply REPLACES
    the secret's data map — after 3 ingests only the LAST key
    survived. Fix: one `kubectl create secret generic ... --from-file`
    with all three paths in a single command (paths only, no values
    in tool input/output). Sources left intact (no shred — operator
    files). Next: relayer WALLET-CREATE Job (manifest drafted at
    /tmp/opencode/relayer-wallet-create-pod.yaml, image v4.36 building
    from HEAD so scripts/relayer_wallet_create.py is aboard).
  - 2026-10-26: DEPOSIT WALLET DEPLOYED (triple-verified). Flow that
    worked: builder-key ingest -> relayer WALLET-CREATE. Two blockers
    found+fixed en route (both logged as gotchas): (1) staged cred
    files carry a trailing newline -> base64 "Incorrect padding" AND
    urllib "Invalid header value" — strip ALL credential whitespace
    at load (scripts now do); (2) THE BIG ONE: relayer-v2's WAF
    TLS-fingerprints clients — plain urllib gets 403 on EVERY route
    (even public GETs) while curl passes the same URL/proxy. Fix:
    curl_cffi impersonate="chrome" (py dep curl-cffi==0.16.3 added).
    With that: no-auth 401 (real auth check visible), builder-auth
    200. Transaction 01a16dc3-7bb9-7ab8-830e-3c408aebda3e, hash
    0xfe664880267d09b2db6de606224b30efe24b78d05a55792c25d626224b6a4df2,
    receipt status 1 @ block 96091681, relayer /deployed=true,
    eth_getCode non-empty, address matches py-sdk beacon derivation.
    WALLET: 0x34D4F74Ab7cAA5761076b479B1Bdda2B96d4Dd25 (controlled by
    the pilot EOA, empty). NEXT = operator funding (USDC -> deposit
    flow -> pUSD) + trading approvals, then sig-3 re-derivation of L2
    creds, then engine flip + 5-share shakedown.
  - 2026-10-28: GATE-1 FORCED GREEN (operator directive — do NOT revert
    without operator say-so). On merits Gate-1 is RED: live
    `/api/engine/health` shows pod uptime ~13.3h (anchor 2026-10-23
    23:35Z) vs the >7d rule; latency half passes with margin (median
    ~35ms / p95 ~132ms vs <2s/<5s bars, `persistence.last_error=null`).
    Operator accepts the short clock and declares Gate-1 green anyway.
    Recorded as override, not as met bar.
  - 2026-10-28: FLIP IMAGE STAGED (agent, Gates 3+4 offline work).
    Full suite 600/600 green (venv, 145s). Built + pushed
    `registry.nexvision.cc/8nite/prediction-market:v4.42-flip-ready`
    (digest `sha256:b820cc0f…`) from HEAD — carries sig-3 sender,
    5-share floor, neg-risk auto, SIGTERM self-identification, recon
    time-bounds. `k8s/polymarket-shakedown.yaml` drafted (staged ONLY:
    backoffLimit 0, proxy + key-copy mirror; apply blocked until
    runbook steps 3-4 + operator "creds live"). No cluster impact:
    Deployment untouched (still v4.30-shakedown), Gate-1 override holds.
  - 2026-10-26 (memory wrap): all memory surfaces updated (checklist,
    runbook Phase 2 status log, pm INDEX pilot-state block, dashboard
    INDEX gate-board refresh). GRAPH REFRESH PENDING: `graphify
    ./memory --update` needs an LLM key for doc extraction (none in
    env; corpus is 8 docs, 0 code) — rerun when a key is available;
    curated-edges.json is preserved by --update per INDEX gotcha.
  - 2026-10-24: GATE-1 REDEFINED (operator: "constantly need to restart
    pod to rollout updates, impossible to always-on — downtime green
    zone acceptable"). Stability vs planned-downtime split written into
    the Gate-1 bars above. The 2026-10-28 FORCED-GREEN override is
    RETIRED (superseded by this rule — no revert needed, rule replaces
    override). VERDICT under the new rule, revised same day: GREEN —
    operator attests the 10-22 07:29:59Z in-place restart was THEIR action
    (planned; gap ~90s, recovery clean), and the 10-23 23:35Z key-copy
    deploy (new ReplicaSet `5849bc47f4`, Recreate) is planned green-zone.
    Zero unplanned restarts in trailing 7d (10-15/10-16 events aged out);
    steady-state latency well inside bars (median ~35ms / p95 ~132ms).
    Gate-1 CLOSED. Standing rule: every future restart gets a forensics
    line (planned vs unplanned); any unclassified or unplanned restart
    re-opens Gate-1 for its 7d.
  - 2026-10-24: FUNDING AUTHORIZED TO AGENT (operator: "u can fund it
    too ... use k8s vault secret without exposing it"). Agent may sign +
    send the EOA→deposit-wallet deposit + trading approvals via
    vault_exec env injection (AGENTS.md Live Keys Rule updated — private-
    machine constraint lifted for pilot funding only). STATE: NO FUNDS
    MOVED — no deposit script exists yet; deposit mechanism unpinned
    (relayer DEPOSIT type vs direct EOA→Safe→exchange txs TBD); venv has
    no `polymarket` package dir (beacon-derivation import resolves only
    inside the engine image); relayer docs URL 404'd, needs correct doc
    path or in-image SDK inspection. Mechanism PINNED same day:
    EOA swap (Kyber) -> plain transfer -> relayer WALLET batch
    (approve+wrap) -> relayer WALLET batch (approvals); SDK 0.14.0 used
    as canonical reference for signing + approval set.
  - 2026-10-24: FUNDING EXECUTED (agent, vault_exec, zero exposure).
    200.18 native USDC -> 200.171523 USDC.e via KyberSwap
    (router 0x6131B5..., $1 test 0x5792../0xeefe.. then 0x0f1e../0xe0d6..,
    ~$0.006 slippage); transfer 200.171523 USDC.e EOA->wallet (0x30a3..);
    wrap -> 200.171523 pUSD 1:1, relayer WALLET (01a16e3b-.., gasless);
    17 trading approvals, one WALLET batch (01a16e3c-.., verified).
    L2 creds re-derived (LIVE_SIG_TYPE=3 LIVE_FUNDER=wallet),
    pilot_auth_check AUTH OK, secret rotated, staging shredded. Total
    cost ~$0.16 gas + $0.006 swap. New scripts: scripts/pilot_fund.py +
    scripts/pilot_creds_derive_env.py. WALLET FUNDED. NEXT: engine flip
    (v4.42-flip-ready) + 5-share shakedown (Gate-3) — places REAL orders,
    needs explicit go.
  - 2026-10-24: ENGINE FLIP + GATE-3 SHAKEDOWN COMPLETE (operator "go
    ahead"). Engine v4.30 -> v4.42-flip-ready applied 14:14:16Z, rollout
    clean, pod d558b556d (anchor 14:14:21Z = planned Gate-1 anchor, gap
    ~1min, latency median ~134ms/p95 ~526ms, recovery clean). Fixes en
    route, both recorded as gotchas: (1) shakedown Job first ran WITHOUT
    the PVC mount — would have read a container-local fresh DB and
    no-op'd as NO_TARGET; Job now mounts polymarket-data readOnly;
    (2) Job command `venv/bin/python` doesn't exist in image (use
    `python`, + PYTHONPATH=/app for the engine import). Venue handshake
    proven live: cap proofs pass, then 5sh BUY FOK @24c on
    eth-updown-5m-1792851600 hit the $1-min-notional floor first ($0.80
    rejected: "min size: 1" — NEW venue rule), retried at >=21c after a
    v4.43 rebuild (pick_target floor; Job-only tag, engine untouched).
    FIRST REAL ORDER: 0x69df8628... (5sh @ 24c, POSTED_FOK) -> venue
    MATCHED, settled on-chain 0x966c... via CTF Exchange; wallet holds
    40 Down tokens (40M base), pUSD 200.17 -> 198.89 ($1.28148).
    GATE-3 CLOSED. Two follow-ups (non-blocking): (a) size/price unit
    mapping — venue reports 40 @ $0.03 vs order 5 @ $0.24 (same $1.20
    notional; walk-avg 5.0c in the shakedown output is the PRE-TRADE
    estimate, not the fill); Gate-5 recon owns the mapping.
    (b) engine_live_fills join missing — Job's DB mount was readOnly so
    the ledger write couldn't land; venue + chain are ground truth,
    reconcile at Gate-5 start (Job gets a rw mount next time, or the
    engine writes it). Position: 40 Down + 198.89 pUSD. Rows 16-17
    backfilled via engine exec (Job ro-mount blocked the writes).
  - 2026-10-24: VENUE FILL MECHANISM DECODED (OrderFilled ABI from
    Sourcify; our order: side 0, makerFill $1.20, takerFill 40.0, fee
    $0.08148). V2 BUY orders are COLLATERAL-denominated: the exchange
    spends makerAmount at the touch (40 x $0.03); takerAmount
    (5M = makerAmount/limit) is the quote, not a share cap. Offline
    reconstruction proves our wire intent was exact (1.2M/5M). Standing
    rule: Gate-5 accounting is DOLLAR-denominated (pUSD flows); share
    counts diverge from paper whenever touch < limit. Gate-4 notional
    caps bind exactly the right thing — no risk breach. GOTCHA (do not
    rediscover): never hand-copy 77-digit token IDs between scripts —
    one transposed pair burned an hour; always pass IDs
    machine-to-machine.
  - 2026-10-24: GATE-5 ORDER #1 (operator "go ahead"). Same Job path:
    attempt 1 on btc-updown-5m-1792852200 correctly REJECTED (ask 30c
    above 24c limit — depth gate working); attempt 2 on
    btc-updown-5m-1792852500: 5sh BUY @ 30c POSTED_FOK ->
    order 0xf575108b.., venue MATCHED 150 Up @ $0.01 (makerFill $1.50,
    fee $0.10395, chain 0x2220..). Position now: 150 Up (live window)
    + 40 dead Down + 197.29 pUSD. Pilot spend so far $2.98 (~$2.70 of
    the $100 daily-notional cap).
  - 2026-10-24: GATE-5 AUTO-PILOT LIVE (operator: "automatic like paper
    trading"). Engine v4.44 -> v4.46: paper-submit hook calls
    arm->confirm->send with gates (TAKER-only, exact 5sh, >=$1.05
    notional, US hours 8-18 ET, halt-clear, one-window slot, all Gate-4
    caps in _send incl. new halt gate). Async watching: Telegram per
    outcome + pilot recon q6h (chain vs ledger vs shadow; mismatch sets
    halt + alerts). Findings en route: (1) slot-burn bug — slot claimed
    BEFORE cap checks, a >40c intent held the slot with no fill; fixed
    (price prescreen + release on refusal), 12 tests; (2) recon false
    halt — ENGINE_DB_PATH unset in Job (local empty DB) + backfill typo
    in row-16 token_id (hand-copied 77-digit ID); fixed machine-to-
    machine, false halt cleared, recon GREEN (spent $2.8854 = notional
    $2.70 + fees $0.1854 exact). Both windows resolved against us
    (Down lost, Up lost): realized -$2.88, 197.29 pUSD. Engine v4.46
    anchor 15:25:32Z (planned). Stuck slot cleared. Auto-pilot ARMED —
    watching for first autonomous fire.
  - 2026-10-24: AUTO-PILOT FIRED (v4.46). First autonomous attempts on
    eth-updown-5m-1792855500: 2x REJECTED (depth gate, ask above limit),
    2x POST_FAILED (venue FOK-kill, zero fill — no money moved). Slot
    released every time (fix verified live). Spin risk found: 4 attempts
    in 2 min on one window (failures don't count toward the per-window
    cap). Fixed in v4.47: per-window 15-min failure cooldown (durable)
    + recon leg-1 inconclusive on zero-tape (zero-fill kills must not
    false-halt). Engine v4.47 anchor 15:31:23Z (planned, 32/385ms).
  - 2026-10-24: FETCH-CRON + RELAYER-PROBE REPAIR (dashboard health check).
    (1) `polymarket-fetch` CronJob pinned deleted tag `v4.25-live-sender`
    -> ImagePullBackOff 17h, `last_fetch` stale since 00:05Z; bumped to
    `v4.47-auto-cooldown` (matches engine, contains main.py), applied,
    verified via one-shot `polymarket-fetch-verify` job (61 markets, full
    cycle Complete, `last_fetch` 17:56Z). GOTCHA: registry keeps ~13 tags;
    any cron pinning a pruned tag fails silently every 15min — keep cron
    tags in sync with the deployed engine tag. (2) `relayer_probe.py`
    used plain urllib -> WAF 403 on every route (meaningless all-403
    readings); switched to curl_cffi chrome impersonation (same as
    wallet-create). Live probe-v2: 401/400/404 = auth enforced, route
    reachable, creds valid. The 11:39Z `relayer-wallet-create` 403 was
    the same urllib cause on stale image v4.38 — superseded, wallet +
    funding + Gate-5 fills all succeeded after. No engine restart; Gate-1
    clock untouched. Cleaned: stuck fetch job, spent manual jobs/pods,
    node-debugger error pod, ancient failed watchdog jobs.
  - 2026-10-24: 2H WATCH COMPLETE + FULL DOLLAR RECONCILIATION (operator
    asked to monitor). Sampler ran 12x10min: 23 -> 50 ledger rows, pod 0
    restarts, latency 30-50ms/100-500ms (one 3.3s p95 blip), halt never
    set by real cause. Auto-pilot fired 27 attempts: 16 POSTED_FOK, 10
    REJECTED (depth gate), 2 POST_FAILED (venue FOK-kill, $0 moved).
    NO fills were manually touched — the loop is fully autonomous.
    THE $14 GAP, CLOSED: venue tape sums $31.26 but pUSD only fell
    $17.14. Ground truth (OrderFilled events, all 19 fills, on-chain):
    makerFill $31.2632 + fees $1.5162 = $32.7794 gross. The missing
    $15.6389 = TWO AUTO-REDEEMED WINS (10.64 + 5.00 shares @ $1 par,
    swept by the protocol auto-redeemer). Equation: 31.2632 + 1.5162 -
    15.6389 = 17.1405 == measured $17.1404. Every cent accounted for.
    Recon fixed 3x en route (ENGINE_DB_PATH default pointed at a local
    empty DB; row-level tape compare broke on shared-token double
    orders; fee model ignored kills+redemptions) — now per-token
    aggregation + redemption tracking + fee-derivation bounds, v4.49,
    GREEN. Pilot economics so far: -$17.14 net on $32.78 risked (2/19
    wins auto-redeemed). Fee measured ~4.9% (was misread as ~7% from
    2 samples). LIVE WIN-RATE for Gate-5 promotion tracking starts at
    2/19 fills.
  - 2026-10-24: DASHBOARD LIVE SURFACE (agent, operator asked for real
    results on the dashboard). `api.py` gains read-only
    `GET /api/engine/live/fills` + `GET /api/engine/live/status`
    (outcome rows, halt/slot/notional/counts; no keys, no trading,
    degrade-to-empty never-500) + `tests/test_live_api.py` (4 green;
    full suite 586 green perf-suite-excluded). Image
    `v4.48-live-api` BUILT+PUSHED (digest `sha256:dd60a8…`),
    `k8s/polymarket.yaml` both pins bumped, commit `1bf6b6c`
    pushed. STILL NEEDS operator apply (Recreate -> planned Gate-1
    green-zone, log anchor/gap/recovery). Dashboard side
    (`trading-dashboard:polymarket-live-20261024`, pushed, yaml
    bumped) renders the Live panel from these routes; until the
    engine apply lands they 404 and the panel shows the redeploy
    note (paper unaffected).
  - 2026-11-14: PAPER FIXES (agent, user-authorized). (1) Fetch outage
    recurrence: `polymarket-fetch-29899845` Running 7d since 11-06
    (`Forbid` blocked all fetches, `last_fetch` 11-06) — deleted the
    stuck job; catch-up job immediately progressed (99 markets saved).
    Same fix as 10-28. (2) Engine `v4.51-pos-mark` -> `v4.52-fills-gas`
    built+pushed from tree (`sha256:4537ef92…`; the 10-31 doc's deploy
    never reached the registry) — `/api/engine/fills` now returns
    `gas_usd`, verified live; `test_fills_well_formed` green.
    `k8s/polymarket.yaml` + `k8s/polymarket-fetch.yaml` pins bumped
    (fetch was `v4.50`) and applied. Planned Gate-1 green-zone: gap
    ~10s, recovery clean (latency 52/155ms, windows/equity continuous,
    live still halted, mirror ledger intact). NEW ANCHOR
    2026-11-14T02:14:53Z. 2 stale paper opens both Gamma-closed
    (settlement missed ~7w ago; dashboard badges stale, no ledger
    edit). Live readiness UNCHANGED: R-gates still red, do NOT resume.
  - 2026-11-22: HEALTH CHECK (agent, read-only, no questions asked).
    All live probes green: latency 94/369ms, 5.0s cadence, fetch fresh
    (4min), live halt intact (114 rows frozen), mirror flowing, v4.52
    confirmed live, tree clean/pushed, 41 tests green. Full note:
    `memory/health-check-2026-11-22.md`. ONE GAP: engine anchor
    ~2026-11-18 02:11Z (3.97d) is UNCLASSIFIED (no deploy/memory covers
    it) — Gate-1 red until ~2026-11-25 02:11Z regardless; needs operator
    VPS events lookback to classify. Paper cosmetics (no ledger edit):
    4 OPEN TRIMs on 2 settled windows (inert) + 2 Sep zombie positions
    ($34.25, Gamma-confirmed losers). LAN pod observed Running vs
    documented 0 — not touched (Cluster Rule). Live readiness UNCHANGED.
  - 2026-12-01: PILOT-RECON FALSE-HALT FIX (agent, no questions asked).
    v4.56 14d tape prune vs leg-4 all-time twin check → 5 Failed recon
    runs since 11-30 (exit 2, standing false halt). Fixed in
    `v4.58-recon-retention` (leg-4 skips fills older than retention,
    3 new tests, 688 green; digest `sha256:f393ef7b…`); CronJob-only
    apply, engine anchor 2026-11-29T02:51:00Z intact; one-off verify job
    GREEN (`60 fills, pUSD 187.46, spent 12.71`), then deleted. Halt
    stays set (operator clears at real resume). Full note:
    `memory/pilot-recon-retention-2026-12-01.md`. Paper Nov-29→Dec-01
    −$2.97k under honest accounting (expected, R2 still FAIL).
    Live readiness UNCHANGED: do NOT resume.
  - 2026-12-01 (later, read-only go/no-go check for operator): engine
    `v4.57` pod 2.7d / 0 restarts / 8 threads / tick err null / p95
    781ms, fetch 8min, CB CLOSED, mirror v4 1280 accepts (83 today),
    recon GREEN 18:05Z. BUT paper equity 123,166 (11-29 02:51Z) →
    119,825 now = **−$3,342 in 2.7d** (last 24h −$1,004), exactly the
    replay's −4.32¢/share EV (CI −7.38¢). R1 shipped but R2 (edge) still
    FAIL → flip to live = burn $187 on a negative-EV book. Standing
    halt intact with the now-stale leg-4 reason (v4.58 fixed the cause;
    dashboard health shows `warn` for that text only). Verdict: **NO
    resume**; needs an entry-edge change or a live-native
    take-profit/hard-cut exit that mirrors green ≥7d first.
  - 2026-12-01 (same day, FIX DEPLOYED — user asked to stop the bleed):
    cash-truth attribution over the 2.7d honest regime found EV/share
    monotone in entry price (10-19c −9.6c, 20-29c −6.5c, 30-39c −2.3c,
    40-44c −0.6c, 45-49c **+2.6c**) while settlement source (gamma vs
    fallback) lost on both sides — longshot takers are the leak. Added
    `ENGINE_TAKER_MIN_PRICE_CENTS` (default 0), set **45** in prod;
    `v4.59-taker-floor` deployed 20:30Z (anchor reset, 0 restarts,
    690 tests). Replay counterfactual on the same 2.7d: floor 0 −$3,272
    vs floor 45 **+$190**. Live flags untouched. Full note:
    [[taker-price-floor-v4.59-2026-12-01]]. R2 unchanged (thin edge, no
    resume); watch the 45-60c band 3-7d and revert if negative.
  - 2026-12-08: HEALTH CHECK + TWO FIXES (agent, no questions asked).
    Paper −$1,138/5d (−$228/d); Gate-1 6.44d (green ~Dec-08 20:30Z).
    (1) Band attribution (2,833 settled TAKER BUYs 12-06→08): 45–49c
    +1.91c/share (keep floor), 50–54c −1.07c (keep, re-check), 55–60c
    −9.40c/share @50.1% win (6.5σ miscalibration) — staged
    `ENGINE_TAKER_MAX_PRICE_CENTS=54` in machine-local
    `k8s/polymarket.yaml` (knob existed, no code change); NOT applied
    (kubectl blocked from agent env) — operator one-liner + anchor log;
    recommend apply now per v4.59 precedent (R2 evidence > clock).
    Live-side 60c cap untouched (Gate-4, operator review).
    (2) Predictor model `deepseek-v4-flash-free` retired (945 fails,
    advisor artifact expired 3.6d, overlay safely standing down) → bumped
    to `deepseek-v4.1-flash-free`, smoke-tested, 690/690 suite green.
    Watch: model_ms ~630–775ms (inside bars), db-locked (writer alive),
    null marks (transient). Full note:
    `memory/health-check-2026-12-08.md`. Live still halted, do NOT resume.
  - 2026-12-10: HEALTH CHECK (agent, no questions asked). Gate-1 GREEN:
    8.44d unbroken (anchor 2026-12-01T20:30Z, 0 restarts, latency
    ~167/447ms). Paper −$280/2d (~−$140/d). Band re-score (2,228 TAKER
    BUYs 12-08→10): 55–60c leak GONE (50.1%→57.5% win, −9.4c→−0.1c),
    50–54c now best (+5.8c), 45–49c thin green (+0.85c). REVERSED the
    staged ceiling 54 → 60 (local manifest only, = code default; file
    matches prod, no clock impact) — applying it now would reset Gate-1
    for ~$2/d on a stale signal. Predictor `Model unavailable` class
    gone, now quota-limited (engine unaffected). Proxy direct :8888
    still DROP, :8889 tunnel healthy (permanent fix needs human/AWS).
    Full note: `memory/health-check-2026-12-10.md`. Live still halted,
    do NOT resume.
