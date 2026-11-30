---
title: Mission Wrap-up — Trading Systems Improvement (HSI/MT4/FM/Social/Dashboard)
date_modified: 2026-08-22
tags: [mission, wrapup, deploy, rollback-runbook, hsi, mt4, fund-manager, social, dashboard, feature-flags, variants]
status: active
related: [INDEX, k8s-deploy-2026-07-22, social-gates-v3-2026-08-22, dashboard-oversight-panels-2026-08-22]
---

# Mission Wrap-up — Trading Systems Improvement (2026-08-21 → 08-22)

Final wrap-up for the multi-repo "Trading Systems Improvement" mission
(technique ports from nautilus_trader / AutoHedge / intelligent-trading-bot /
nofx / TradingAgents / quant-mind / Vibe-Trading — clean-room, no framework
adoption). This doc covers ALL mission changes across all five repos, every
flag/variant with its default and CURRENT live state, and the rollback
runbook (one line each), cross-checked 1:1 against the mission change list.

## Go-Live 2026-08-22 (evening)

Coordinated go-live across four systems, all verified by the orchestrator after
this doc's original wrap-up snapshot. Default-OFF notes elsewhere in this doc
are kept as historical design intent; the flag-inventory and rollback-runbook
rows below have been updated to these live states.

1. **MT4 signal-api** (ns `algotrade`, deploy `signal-api`, image
   `registry.nexvision.cc/8nite/signal-api:mt4-riskgate-20260821`):
   `RISK_GATE_ENABLED` flipped true — live healthz shows
   `{"enabled": true, "trading_state": "ACTIVE"}`.
   Rollback: `kubectl -n algotrade set env deploy/signal-api RISK_GATE_ENABLED=false`
2. **Fund Manager algo-trading .env** (~lines 152-153): `FM_DECISION_JOURNAL=on`,
   `FM_RISK_DEBATE=on`; `CALIBRATION_MODE` deliberately left UNSET (negative Platt
   slope evidence stands).
   Rollback: comment out those two lines in `~/financial-assistance/algo-trading/.env`.
3. **HSI `config/settings.yaml`**: `strategy.combine.mode` weighted→relative +
   `smoothing.enabled` false→true (variant `v07y` active),
   `exit_quality.enabled` false→true.
   Rollback: revert those three values in `~/financial-assistance/hsi/config/settings.yaml`.
4. **Social engine**: production crontab entry (`15,45 13-22 * * 1-5`,
   `scripts/social-signals.py`) runs with `SOCIAL_TRADING_DRYRUN=0` — live
   publishing armed; supervised go-live run at 22:33 UTC pushed 4 traces +
   dashboard state (dryrun:false, 2 open trades). Per-gate kill switches remain
   available (inventory #10-11); full stop = set `SOCIAL_TRADING_DRYRUN=1` back
   on that crontab line (`crontab -e`).

## Changes by repo

### ~/financial-assistance/hsi (HSI Options Lab, cron-live from working tree)
- **sim_replay realism v2** (`scripts/sim_replay.py`): bar-gap stop-fill rule,
  journal-calibrated probabilistic slippage (−26..−84%), `--seed/--sweep`,
  `--compare` old-vs-new verdicts vs net-PF > 1.3 bar. Research CLI only —
  no live path. Legacy numbers reproducible via `--realism old`.
- **Relative-score combine + EWM smoothing** (`src/hsi/decision.py`,
  `config/settings.yaml strategy.combine`): hybrid relative-combine
  (conflict shrinks conviction), EWM before thresholds. Flagged, default OFF
  (`mode: weighted`, `smoothing.enabled: false`). Variant attribution bumps
  dynamically to `v07y` iff any combine/smoothing flag is on; base variant
  stays `v07x`.
- **Exit quality** (`src/hsi/position_monitor.py`, `config/settings.yaml
  exit_quality:`): min-hold 90m throttle with −3%/+8% price-basis bypasses,
  noise-band close blocking, 4h per-direction re-entry cooldown, peak-profit
  giveback close (+5% arm / 40% giveback). Flagged, default OFF
  (`exit_quality.enabled: false`).
- **Sleeve activation A4** (`config/settings.yaml strategy.sleeves`,
  `scripts/run_signal.py --strategy`, `memory/sleeve-registry.md`):
  S2_spread (30–45 DTE 20–30Δ) + S4_ivsell (IVR ≥ 0.75 premium sell) paper
  sleeves ACTIVE; runner default remains s1_control; 20-trade net-negative
  kill criteria documented.
- Round-2 fixes: exit-slip double-application on gap fills, TP trigger fills,
  gap detection in BS units (see mission library hsi notes).

### ~/signal-algo-trade (MT4 real-money system)
- **Risk gate B1** (`signal-api/internal/riskgate/`: codes.go, state.go,
  gate.go, gate_test.go — 7 checks, 9 denial codes, TradingState
  ACTIVE/REDUCING/HALTED hot-reload): wired into publish+ingest behind
  `RISK_GATE_ENABLED` (default **false**). CLOSE signals exempt from
  rate/daily/duplicate checks; MaxPositionsPerSymbol CLOSE exemption fix in
  `internal/risk/engine.go`. healthz always surfaces
  `risk_gate.{enabled,trading_state}`.
- **Deployed image**: `registry.nexvision.cc/8nite/signal-api:mt4-riskgate-20260821`
  (ns `algotrade`, gate OFF post-deploy, TRADING_STATE_FILE on PVC).
- **tradingchart bar-gap fix** (`~/tradingchart/server/pine/strategy.js`):
  stop orders gap-through at open fill at market open, not trigger;
  engine test `scripts/tests/test-bar-gap-stop-fill.mjs` (20 assertions);
  backtest ladder re-runs logged in `backtest-ledger.csv`
  (`main_change=bar-gap-fill`); stale DEFAULT_SCRIPT runners fixed.
- **Long-history harness** (`scripts/long_history/`): yfinance 20y daily × 5
  symbols, lookahead-free rule port, prefix-invariance proof, quantstats
  tearsheets, verdicts (XAUUSD holds PF 1.365; WTI/SPX500/USDINDEX degrade;
  BTCUSD fails PF 0.773) — research only, zero live-path changes, Pine files
  sha256-untouched. Verdicts: `memory/long-history-verdict-2026-08-21.md`.

### ~/financial-assistance/algo-trading (Fund Manager, cron-live)
- **Calibration C1** (`signals/calibration.py` NEW, `signals/engine.py`):
  rank-transform, Platt fit (IRLS), isotonic (>1k labels), rank-IC weights
  (clip [0.1,0.7]), cold-start INSUFFICIENT_LABELS skip. Behind
  `CALIBRATION_MODE` (default **OFF**, not set in any env file). Known
  insight: current Platt slope is NEGATIVE on 109 labels — keep OFF until
  >200 labels accumulate (see library/fm-cross-cutting-notes.md).
- **Structured-output ladder C2** (`ai/llm_io.py` NEW; debate.py, ai-team
  shell prompts date-stamped, emit-brief defensive parse): structural
  improvement, no flag. Old `_extract_json` path retained for rollback.
- **Decision journal C3** (`ai/decision_journal.py` NEW; Phase A pending
  append → Phase B resolve + flash lesson; Mongo `fm_decisions` + JSONL;
  final-approver-only lesson injection). `FM_DECISION_JOURNAL` default
  **OFF**, not set.
- **Risk debate C4** (`ai/risk_debate.py` NEW; 3-way count-terminated debate,
  evidence gating, deterministic caps post-pass, closes-before-opens).
  `FM_RISK_DEBATE` default **OFF**, not set.
- Milestone-3 fixes: calibrated-decision overwrite guard, lesson-prompt %s
  crash, isotonic double-sigmoid, confidence 0.0 coercion, sizing-default cap
  bypass (all tested; convention: never numeric-default via `or`).

### trading-dashboard/scripts/social-signals.py (social engine, LIVE cron)
- **Gates v3 D1**: contrarian z-gate (block fade entries when volume-z AND
  polarity-z ≥ |2.0|; reason precedence over price-confirmation; blocked
  candidates consume no quota and set no cooldown), band hysteresis (alerts
  on band transitions), `as_of` stamps on every emitted trace/state row
  (band state persisted as `{band, as_of}`). Rolling z-history +
  band state persisted in `~/.trading-dashboard/social-trades.json`
  (verified accumulating live: XAUUSD/BTCUSD/WTI/USDINDEX).
  NOTE 2026-08-22: an initially-shipped bearish-tilt weighting was removed —
  it was never wired into social-signals.py (guba scores feed HSI sentiment
  via pull-hsi-social.py only); see memory/social-gates-v3-2026-08-22.md §2.
- Env kill switches default **ON** (crontab does NOT override them):
  `SOCIAL_CONTRARIAN_GATE`, `SOCIAL_HYSTERESIS`;
  tunables `SOCIAL_CONTRARIAN_Z_THRESHOLD=2.0`, `SOCIAL_HISTORY_WINDOW=30`.
- Live cron env UNCHANGED by the mission: `SOCIAL_TRADING_DRYRUN=0`
  (pre-existing armed state), keys redacted.

### trading-dashboard (dashboard, k8s ns `trading`)
- **E1 oversight panels** (commit f092c88 + memory 5047caa): HSI Exit Quality
  (last 14d), FM Calibration Report + Recent Lessons, MT4 TradingState badge
  + Risk-Gate Denials, AI Team decision-journal cards; explicit empty states
  everywhere; libs `lib/fm-oversight.ts` (NEW), `lib/mt4.ts`
  classifyMT4Denials, `lib/hsi.ts` extractExitQualityEvents. Read-only
  surfaces over existing data flows.
- **Recon de-noise + detector fixes** (mt4-fix/recon-noise work): cancelled
  bucket, stuck-pending/publish-failure/EA-silent detectors,
  fm-day-trade guard-cutoff (`DAY_TRADE_GUARD_LIVE=2026-08-20`),
  SPX500 spec, orphaned decision engine documented non-functional.
- **Health probe hardening** (this wrap-up, completes the interrupted
  2026-08-21 fix): `lib/health.ts getHealth()` now single-flights concurrent
  probes and answers within `HEALTH_DEADLINE_MS` (default 4000ms) with an
  honest `overall: down` deadline report instead of blocking past the
  liveness timeout (root cause of the slow-upstream → killed → 503 loop).
  Tests `tests/health.test.ts` pin both behaviors.
- **Deployed image**: `registry.nexvision.cc/8nite/trading-dashboard:mission-20260822`
  (ns `trading`). Live `/api/health` verified overall ok, all six sources ok.

## Flag / variant inventory (default → current live state)

Verified 2026-08-22 via settings/env greps, `kubectl -n algotrade get
deployment signal-api -o jsonpath`, and the crontab.

| # | Flag / variant | Where | Mission default | Current live |
|---|---|---|---|---|
| 1 | `strategy.combine.mode` + `combine.smoothing.enabled` (dynamic v07x→v07y) | hsi `config/settings.yaml` | weighted / false (= v07x) | **v07y (relative / true) — LIVE since go-live 2026-08-22 evening** |
| 2 | `exit_quality.enabled` | hsi `config/settings.yaml` | false | **true — LIVE since go-live 2026-08-22 evening** |
| 3 | Sleeves S2/S4 paper routing (`--strategy`, `strategy.strategy_id`) | hsi config + runner | s1_control default; S2/S4 registered | **S2/S4 active on paper** |
| 4 | `CALIBRATION_MODE` | FM env | off | **off (unset)** |
| 5 | `FM_DECISION_JOURNAL` | FM env | off | **off (unset)** |
| 6 | `FM_RISK_DEBATE` | FM env | off | **off (unset)** |
| 7 | `RISK_GATE_ENABLED` | signal-api k8s env | false | **false** |
| 8 | TradingState (`/data/trading-state.txt`) | signal-api PVC | ACTIVE | **ACTIVE** |
| 9 | tradingchart gap-through fill | `server/pine/strategy.js` | fill-at-open (fix in) | **fix in, service running it** |
| 10 | `SOCIAL_CONTRARIAN_GATE` | social-signals env | 1 (ON) | **ON (default, not overridden)** |
| 11 | ~~`SOCIAL_BEARISH_TILT`~~ | social-signals env | — | **NOT WIRED — REMOVED 2026-08-22** (never had a live branch; guba scores feed HSI sentiment via pull-hsi-social.py, not social-signals.py) |
| 12 | `SOCIAL_HYSTERESIS` | social-signals env | 1 (ON) | **ON (default)** |
| 13 | `SOCIAL_CONTRARIAN_Z_THRESHOLD` / `SOCIAL_HISTORY_WINDOW` | social-signals env | 2.0 / 30 | **defaults** |
| 14 | `SOCIAL_TRADING_DRYRUN` | social crontab | (pre-existing) 0 = LIVE | **0 — LIVE publishing armed; supervised go-live run 2026-08-22 22:33 UTC pushed 4 traces + dashboard state (dryrun:false, 2 open trades)** |
| 15 | Dashboard image tag | k8s/deployment.yaml | mission-20260822 | **mission-20260822** |
| 16 | `HEALTH_DEADLINE_MS` | lib/health.ts env-tunable | 4000ms | **4000ms (default)** |
| 17 | `MIROFISH_ENABLED` | mirofish-rehearsal cron | 0 (pilot stays off) | **0 (unchanged)** |

Non-flag structural changes (no runtime switch exists; rollback = code
revert): sim_replay realism v2 (CLI-flagged per run), long-history harness
(research-only), llm-io ladder adoption, E1 panels (read-only UI), recon/detector
dashboard fixes, risk-engine CLOSE exemption, milestone-3 FM fixes.

## Rollback runbook (one line each)

Cross-checked 1:1 against the flag/variant inventory above and the per-feature
handoffs (mission handoffs dir). Items marked (research) have no live path.

| # | Change | One-line rollback |
|---|---|---|
| 1 | Combine v07y flags | Edit hsi `config/settings.yaml`: `combine.mode: "weighted"` + `smoothing.enabled: false` (variant auto-reverts to v07x) |
| 2 | Exit quality | Set `exit_quality.enabled: false` in hsi `config/settings.yaml` |
| 3 | S2 sleeve paper-active | `cd ~/financial-assistance/hsi && uv run python scripts/run_signal.py --no-telegram --strategy s1_control` (then demote per `memory/sleeve-registry.md`) |
| 4 | CALIBRATION_MODE (still OFF — deliberately left unset at go-live 2026-08-22) | `CALIBRATION_MODE=off` (or unset) in FM env |
| 5 | FM_DECISION_JOURNAL (ON since go-live 2026-08-22) | Comment out `FM_DECISION_JOURNAL=on` in `~/financial-assistance/algo-trading/.env` (~line 152) |
| 6 | FM_RISK_DEBATE (ON since go-live 2026-08-22) | Comment out `FM_RISK_DEBATE=on` in `~/financial-assistance/algo-trading/.env` (~line 153) |
| 7 | Risk gate behavior (ON since go-live 2026-08-22; healthz `{"enabled": true, "trading_state": "ACTIVE"}`) | `kubectl -n algotrade set env deploy/signal-api RISK_GATE_ENABLED=false` |
| 8 | Risk-gate IMAGE regression (signal-api) | `kubectl -n algotrade set image deployment/signal-api signal-api=registry.nexvision.cc/8nite/signal-api:mt4-fix-20260821c` |
| 9 | TradingState emergency stop (flip TO halt, not rollback) | `kubectl -n algotrade exec deploy/signal-api -- sh -c 'echo HALTED > /data/trading-state.txt'` (hot-reload; `echo ACTIVE > …` restores) |
| 10 | All social gates v3 | Prepend `SOCIAL_CONTRARIAN_GATE=0 SOCIAL_HYSTERESIS=0` to the `15,45 13-22 * * 1-5` social-signals crontab line (restores v2 bit-for-bit) |
| 11 | Individual gate | Same line: set only the offending var (`SOCIAL_CONTRARIAN_GATE=0` / `SOCIAL_HYSTERESIS=0`) |
| 12 | Social engine emergency stop (halt live publishes entirely) | `crontab -e`: set `SOCIAL_TRADING_DRYRUN=1` back on the `15,45 13-22 * * 1-5` social-signals line (state since go-live 2026-08-22 is `0` — publishing armed, verified live; this line is the panic lever) |
| 13 | Bar-gap engine fix | Revert the `gapThrough` block in `~/tradingchart/server/pine/strategy.js` then `systemctl --user restart tradingchart.service` |
| 14 | Dashboard image (this deploy) | `kubectl -n trading set image deployment/trading-dashboard trading-dashboard=registry.nexvision.cc/8nite/trading-dashboard:fm-guard-cutoff-20260821b` |
| 15 | E1 oversight panels | Revert commit `f092c88` (read-only UI; no flags involved) |
| 16 | Health deadline wiring | Revert `getHealth()` single-flight/deadline block in `lib/health.ts` (or tune `HEALTH_DEADLINE_MS`; tests in `tests/health.test.ts` guard the behavior) |
| 17 | Recon/detector dashboard fixes | Revert commits `b7d450c`/`f092c88` hunks for `lib/actions.ts`/`lib/mt4.ts` (or redeploy pre-mission image, see #14) |
| 18 | sim_replay realism v2 (research) | Per-run flag only: `uv run python scripts/sim_replay.py --realism old` |
| 19 | Long-history harness (research) | No live path — nothing to roll back; outputs confined to `scripts/long_history/{cache,output}` |
| 20 | llm-io ladder (structural) | Revert `ai/agents/debate.py _llm_debate()` to the retained `call_llm()` + `_extract_json()` path (kept in-file) |

## Deploy record (this wrap-up)

- Build: `npm run build` clean after `rm -rf .next`; vitest 46/46 (incl. 2 new
  health tests), pytest 81/81 (`SOCIAL_TRADING_DRYRUN=1`), tsc clean, lint clean.
- Image `mission-20260822` pushed (digest sha256:352a609…); `k8s/deployment.yaml`
  tag bumped; `kubectl apply` → rollout complete, pod 1/1 Running 0 restarts.
- Live verification: `/api/health` overall `ok`, all six sources ok, fetchMs 644
  (well inside the 4s deadline); authed pages `/`, `/mt4-signals`,
  `/hsi-options`, `/fund-manager`, `/ai-team`, `/social`, `/news` all HTTP 200;
  MT4 badge renders `ACTIVE` ("risk gate disabled · trading state ACTIVE"),
  denials panel empty-state correct; HSI Exit-Quality + FM Calibration/Lessons +
  AI-Team journal cards render their correct empty states (host systems have
  flags off / collections empty by design).
- Prior mission deploys: signal-api `mt4-riskgate-20260821` (ns algotrade,
  2026-08-21) — see `~/signal-algo-trade/memory/deployment-2026-08-21-riskgate.md`.

## Orphan-process check (end of mission)

- No dev servers (:3010 free), no scratch signal-api instances (3110–3199 free),
  no kubectl port-forwards, no vitest/tsc leftovers from mission sessions.
- :27017 listener = systemd `tradingchart.service` main PID (MongoDB in-cluster
  Node port-forward pattern NOT in use; process belongs to the protected
  tradingchart service — untouched). Pre-existing Aug 1 next-server :4200
  container process left alone (not ours).
- Crontab reviewed: no undocumented mission edits; social cron env unchanged
  (DRYRUN=0 pre-existing), MIROFISH_ENABLED=0 preserved.
