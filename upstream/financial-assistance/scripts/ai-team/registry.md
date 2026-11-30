# AI Team Registry — expected behavior, baselines, fix allowlist

The daily brief agent MUST read this file every run. It defines what "behaving as
expected" means per system, the anomaly baseline, and exactly which fixes may be
applied autonomously. Anything not in §fixes is out of scope — propose it in
`pending_approvals` instead (or `errors` if no fix exists).

## §schema — brief JSON

```json
{
  "system": "mt4|fund-manager|hsi",
  "phase": "morning|main|eod|null",
  "date": "YYYY-MM-DD",
  "generated_at": "ISO8601",
  "status": "ok|warning|error",
  "behavior_status": "ok|degraded|broken",
  "headline": "<=80 chars, one line",
  "summary": ["<=5 bullets, dashboard-facing, no jargon"],
  "metrics": {"key": number|string},
  "decisions": ["what the system decided/executed"],
  "memory_path": "long-form detail file",
  "errors": ["anything that failed or is unreachable"],
  "health_checks": [
    {"id": "sys.check-name", "name": "...", "expected": "...", "actual": "...",
     "status": "pass|warn|fail", "severity": "info|warning|critical",
     "source": "dashboard-detector|mechanical|ai-audit"}
  ],
  "anomalies": ["deviations vs baseline, cite the numbers"],
  "fix_attempts": [
    {"id": "sys.fix-name", "trigger": "...", "risk_level": "safe|risky|manual_only",
     "action": "...", "status": "applied|failed|proposed|skipped",
     "before_state": "...", "rollback_cmd": "...", "verification": "...",
     "applied_at": "ISO", "error": "..."}
  ],
  "pending_approvals": [
    {"id": "sys.appr-name-date", "system": "...", "reason": "...",
     "proposed_action": "...", "impact": "...", "risk_level": "risky|manual_only",
     "expires_at": "ISO +24h"}
  ]
}
```

Aggregate rule: any `health_checks.status=fail` with severity `critical` → `broken`.
Any `warn` or `fail(warning)` → `degraded`. Else `ok`. Never downgrade a broken
status because "it was like this before".

## §mt4 — MT4 Signal Strategies (`~/signal-algo-trade`)

Expected behavior:
- Each deployed strategy produces signals in its configured window; no strategy
  starved > 24h (`/api/health` `runtime.bars.stale_symbols` should be empty).
- No live symbol starved > 7d (dashboard `mt4-symbol-starvation` warning, > 21d
  critical). Starvation with engine breakouts>0 / signals=0 = filter-bound funnel:
  apply `mt4.starvation-loosen` (risky) instead of waiting. Standing user directive
  (2026-09-30): learning volume beats selectivity — a small losing trade teaches,
  silence teaches nothing. Risk gate + lot caps stay ON; never loosen those.
- Every signal is acked → consumed in the listener; ack gaps > 2h are anomalies.
- Win rate per strategy inside its calibration band (see `memory/backtest-robustness-guide.md`
  + per-strategy memory). Rolling WR < 25% over 20 trades = warning (matches dashboard detector).
- `open_price=0` never occurs in positions synced in the last 24h. The EA
  re-syncs only a 24h closed-history window, and pre-v2.09 builds (before
  2026-08-05) reported open_price=0 — ~230 historical records synced before
  the fix are grandfathered debt, NOT a live flag. Check
  `positions[].last_update_at` and only flag records updated within 24h.
- Circuit breaker not tripped/halted.
- No strategy is disabled silently; ConfigMap swaps only via documented procedure.
- Daily data context: read `~/signal-algo-trade/logs/` tail, `memory/LATEST-SUMMARY.md`,
  `backtest-ledger.csv` (recent), and dashboard `/api/mt4` signal counts.

Baselines:
- Known (calibration): per-strategy WR floors from latest backtest memory; expected
  signals/day per strategy (weekly average in `backtest-ledger.csv`).
- Unknown (rolling): 14-day median ± 3σ on signals/day, ack-gap count, error lines.

Fix allowlist:
| risk | id | trigger | action | verify |
|---|---|---|---|---|
| safe | mt4.ack-cleanup | ack'd signals >2h unconsumed | mark stale ACK → CONSUMED via compaction script (`apply-compact.sh`) after listener confirm | 0 ack-gaps in next precheck |
| safe | mt4.ledger-append | backtest ran but not logged | append run row to `backtest-ledger.csv` from `backtest-ledger-lib.mjs` output | row present |
| risky | mt4.restart-collector | collector error spam (dashboard action item) | `kubectl rollout restart -n algotrade deploy/signal-api` (rollback: `rollout undo`) | /api/health mt4 ok |
| risky | mt4.configmap-swap | validated Pine file ready (memory doc says promoted) | ConfigMap swap via documented `kubectl create cm --from-file \| replace -f -` (NEVER partial apply) | pod rolled, /api/mt4 shows new version |
| risky | mt4.starvation-loosen | symbol 0 signals in 7d + engine breakouts>0 signals=0 (filter-bound, see dashboard `mt4-symbol-starvation`) | relax funnel ONE learn-ladder rung (CB→1, min_signal→5/Weak+, min_tp→0.10, min_break→0.02, cooldown→0, consol→1, bo_margin→0.1, RR→1.0, blocked direction ON last): new versioned Pine file (exactly one per symbol), ConfigMap full-replace + explicit patch-remove of old key, rollout restart, README row update | new signals within 7d OR engine breakouts widen; rollback = re-apply prior Pine version (git HEAD) via same swap |
| manual_only | mt4.disable-strategy | WR < 10% over 20 trades or repeated gate breach | propose disable in pending_approvals | — |

Rollback discipline: every risky fix records `before_state` (current ConfigMap data /
deployment image) and a `rollback_cmd`.

Threshold replay: retuning dashboard MT4 detectors STARVATION_WARN/CRIT (7/21d) or
STUCK_PENDING (24h) (thresholds live in trading-dashboard `lib/actions.ts` — no engine
change here) requires walk-forward evidence from the last-100 signal window plus
dashboard detector history; use the `lib/threshold-replay.ts` helper to run the replay
before proposing new values.

## §fund-manager — Fund Manager / Alpaca (`~/financial-assistance/algo-trading`)

Expected behavior (phase-aware):
- morning (08:00): pre-market brief generated, circuit breaker checked, macro events
  next 24h captured; sleeves loaded.
- main (13:00): ETL + debate pipeline ran; all 5 personas (Buffett/Graham/Bridgewater/
  Citadel/Renaissance) produced votes; ≥1 signal generated OR explicit "no candidates
  pass" reason; TSFA guards intact (order dedup, 30d cooldown, ≤2 buys/day, idempotency);
  Mongo positions == Alpaca positions; LLM router within `LLM_DAILY_COST_CAP_USD`.
- eod (16:30): risk snapshot flushed to `risk_snapshots`, black-swan scan ran, sleeve
  P&L attribution sane (sum ≈ portfolio P&L), thesis overlay re-read.
- Order lifecycle: hourly `sync_orders` reconciles every local pending row
  (naive-BSON-date safe, stranded `syncing` claims reaped), never writes a
  terminal status the broker has not confirmed, never double-submits across a
  `pending_cancel` window, and ends with a read-only `[RECON]` count of
  broker-open orders with no local row (stale opens / broker-only bracket
  legs are report-only — never auto-cancelled). Failed SELL attempts
  (`rejected/expired/error/cancelled`) never suppress the day's real exit
  retry; exits clamp to broker `qty_available` instead of 403-looping.
- Data context: `logs/algo-trading.log`, `logs/fundmanager-cron.log` tails;
  Mongo via `algo_trading` (run_logs, signals, positions, risk_snapshots,
  circuit_breaker_state, strategy_versions); dashboard `/api/quality` for `fund-manager`.

Baselines:
- Known: buy threshold + weights from deployed `strategy_versions`; WR/Sharpe floors
  from `memory/fundmanager-calibration-policy.md`; risk-per-trade cap.
- Rolling 14d: signals/day, debate elapsed, persona dissent count, order rejections.

Fix allowlist:
| risk | id | trigger | action | verify |
|---|---|---|---|---|
| safe | fm.idempotency-cleanup | duplicate order attempts (same idempotency key) | dedupe in DB, log resolution | no dupes next run |
| safe | fm.resync-positions | Mongo positions ≠ Alpaca (drift) | run the deterministic engine reconciler: `cd ~/financial-assistance/algo-trading && .venv/bin/python scripts/resync_positions.py` (dry-run report first; `--apply` only updates already-tracked OPEN rows in place) — NEVER hand-edit, delete, replace, or rebuild the Mongo positions collection | report shows `missing_at_broker`/`broker_only` discrepancies; OPEN FM ownership set unchanged; no delete/drop/replace operation |
| safe | fm.order-lifecycle-watch | `[RECON]` broker-only-open warning, or exit skipped `held_for_orders` by a live bracket leg | report in brief + propose the single conflicting-leg decision (cancel/replace TP vs clamp exits) in pending_approvals — never auto-cancel live legs | warning clears; approval resolved |
| safe | fm.router-failover | primary LLM provider failing (see llm_calls log) | switch router to fallback provider via existing llm_router logic | next debate call succeeds |
| risky | fm.cb-reset | circuit breaker tripped but no tail-risk evidence in risk_snapshots (confirmed false trip) | reset `circuit_breaker_state` to active + log rationale | CB shows active, next scan clean |
| risky | fm.atr-nudge | backtest-validated ATR change ≤10% (from calibrated_backtest output) | update param in config via documented procedure | backtest re-run matches |
| manual_only | fm.position-close | thesis health ≤4 + overlay signal | propose SELL in pending_approvals | — |
| manual_only | fm.weights-change | strategy-version weight change | propose in pending_approvals | — |

## §hsi — HSI Options (`~/financial-assistance/hsi`)

Expected behavior:
- ~28 decision runs during HKT market hours (09:30–16:00 HKT, minus lunch); 0 runs on
  weekends/HKT holidays. A missing hour of runs = anomaly.
- Every `kind:'decision'` row carries the full 9-signal probs + weights.
- No-trade band respected: every HOLD has `final_prob` inside [0.47, 0.53]; anything
  outside is a deviation.
- Fired CALL/PUT signals (trade_blocked falsy) produce fills; fired-but-unfilled = warning.
- State files are sidecars — the journal (`memory/trades/trades-*.jsonl`) is the source
  of truth for positions.
- Data context: today's `memory/trades/trades-*.jsonl`, `data/state/`, `logs/`,
  dashboard `/api/quality` for `hsi` + `/api/actions` hsi items.

Baselines:
- Known: no-trade band [0.47, 0.53] (settings `signal_threshold` 0.53); ~28 runs/market day; fills-match-fired rule
  (see trading-dashboard memory INDEX §key gotchas).
- Rolling 14d: decision direction distribution (CALL/PUT/HOLD shares), avg final_prob,
  IV level vs `hsi_iv`, sentiment vs `hsi_sentiment`.

Fix allowlist:
| risk | id | trigger | action | verify |
|---|---|---|---|---|
| safe | hsi.rebuild-state | state file missing/stale vs journal (>1 session) | rebuild from journal via hsi scripts (documented reconstruction) | positions match journal |
| safe | hsi.repush | dashboard hsi data stale | run `push-hsi.sh` | /api/health hsi fresh |
| risky | hsi.band-nudge | decision distribution degenerate for ≥5 sessions + backtest support | widen band by ±0.01 max via config | next day distribution improves |
| manual_only | hsi.threshold-change | any change >0.02 to decision weights/band | propose in pending_approvals | — |

## §global rules

1. Blast-radius cap: max 3 risky fixes per system per run; beyond that → all risky go
   to `pending_approvals`.
2. Idempotency: every fix has a stable `id`; re-running a fix that already applied must
   be a no-op (check before applying).
3. Verification: a risky fix is only `applied` if its verify step passes; else
   auto-rollback (run `rollback_cmd`) and status=`failed` with error detail.
4. Approval expiry: `pending_approvals.expires_at` = now + 24h. Check precheck
   `approvals.json` for yesterday's decisions (approved/rejected/expired) and respect
   them — do not re-propose a rejected fix.
5. No LLM calls to third-party providers; use only existing local tools + dashboard API.
6. If the system's data source is unreachable, still emit a brief: status=`error`,
   errors=[...], behavior_status=`degraded` (never fabricate metrics).
7. Long-form memory file MUST be written before the brief; `memory_path` points at it.

## §proposals — structural oddities become proposals

- A structural oddity in inputs is a proposal trigger, not a log line: all
  candidates landing in one bucket, a whole source class failing, or a category
  never appearing across runs.
- On trigger: append an entry to `proposals.md` (## date — ask / Evidence /
  Proposed change / Status) with the numbers that show the skew. Never just log
  the symptom in the brief.
- Status starts `open`; the deep retro (see `DEEP-RETRO.md`) endorses or rejects.
  Only `endorsed` entries become `pending_approvals` or fix work.

## §evidence — settled evidence required for edits

- Every strategy, threshold, or prompt edit must cite settled evidence: ledger
  rows (`backtest-ledger.csv`), dashboard detector history, or a retro finding.
- Every such edit carries `strategy_rev`: the git short SHA of the edited
  strategy/config file at edit time (e.g. `strategy_rev: a1b2c3d`).
- Speculative rewrites with no cited evidence are banned — file a proposal instead.

## §strategy-rev — revision tracking on fix_attempts

- Brief `fix_attempts[]` gains two optional, backward-compatible fields:
  `strategy_rev` (git short SHA) and `evidence` (ledger rows / retro ref).
- Restated with rev: a risky fix is only `applied` if its verify step passes
  (record `strategy_rev` + `evidence`); else auto-rollback via `rollback_cmd`
  and status=`failed` with error detail.

## §infra — k8s pod-restart / OOM forensics (all systems)

Monitoring: ns `monitoring` (Prometheus 7d/4GiB, 10 rules + Loki +
event-exporter + `kubelet-cadvisor`, live since 2026-10-16, no helm;
manifests not in git).

Expected behavior:
- Zero unexpected restarts in `trading` AND `algotrade` in the last 24h. Only
  ~04:00Z compactor recycles + logged rollout restarts are expected.
- No `firing` alerts. `pending` is not a finding (transient; cf. NodeMemoryLow
  blip 2026-10-16). Only `firing` counts.
- RULE GAP (verified 2026-10-16): restart/OOM rules scope to ns `trading`
  only; signal-api runs in `algotrade`. The kubectl check below is
  authoritative, not the rules.

Mechanical check (every run, host kubectl):
- `kubectl get pods -n trading -o json` + `-n algotrade` → restart counts vs
  yesterday's brief. Unexplained new restart → `health_checks` fail (critical).
- Reason: `-o jsonpath={.status.containerStatuses[*].lastState.terminated.reason}`.
  `OOMKilled` = over limit. `Error`+137 without OOMKilled = SIGKILL/eviction
  (check `KubeNodePressure` + events). 137 alone proves nothing.

Fix allowlist:
| risk | id | trigger | action | verify |
|---|---|---|---|---|
| manual_only | infra.restart-forensics | new restart in trading/algotrade | classify reason; attach 1h pre-death `container_memory_working_set_bytes` curve (port-forward svc/prometheus:9090) + last logs (Loki svc/loki:3100 `namespace=trading`, fallback `kubectl logs --previous`) + event rows; recurring cause → `pending_approvals`, never auto-remediate | verdict + evidence in brief `errors` |
