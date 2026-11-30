---
title: Troubleshooting and Known Issues
date_modified: 2026-11-20
tags:
  - debugging
  - mt4
  - frontend
aliases:
  - Known Bugs
---

# Troubleshooting and Known Bugs

This document serves as a persistent record of resolved bugs and best practices.

## MT4 WebRequest 4014 Error
When the `SignalBarCollector.mq4` (publisher EA) fails with a WebRequest (4014) error:
- Commonly caused by the `signal-api` URL being blocked or not whitelisted in the MT4 terminal options.
- Fix: Ensure `Tools > Options > Expert Advisors > Allow WebRequest for listed URL` includes the correct endpoint.

## Configuration Management Bug
**Issue**: EA configurations drift from the backend state.
**Solution**: We instituted a central API-driven pattern. `extern` or `input` variables for trading parameters should be avoided in MQL4 code. EAs periodically poll `GET /api/v1/config` to refresh their active rulesets.

## Vite Axios Import Issue
**Issue**: Frontend build failing with `[plugin:vite:import-analysis] Failed to resolve import "axios"`.
**Solution**: `axios` MUST be explicitly added to `package.json` dependencies and `npm install` must be correctly executed, since Vite strictly analyzes module imports in `.tsx` files. Always check `node_modules/axios` before assuming the code is incorrect.

## Empty `codex-system-debug` Session Logs
**Issue**: `logs/codex-system-debug/<run>/session.log` can be empty even when the cron run executed successfully.
**Cause**: Newer Codex CLI builds emit most transcript output on `stderr`, while `scripts/run-codex-system-debug.sh` originally piped only `stdout` into `tee`.
**Solution**: Capture both streams in the runner:
- `"$CODEX_BIN" exec ... 2>&1 | tee "$RUN_DIR/session.log"`
This preserves full run transcripts for postmortems and runtime audits.

## Intermittent MT4 WebRequest 5203 (Collector/Executor)
**Observed**: 2026-04-13 to 2026-04-14 in live runtime logs for both `SignalBarCollector` and `SignalExecutor`.
- Collector sample: `WebRequest failed for XAUUSD: 5203`
- Executor sample: `GET failed: 5203 url=.../api/v1/signals/poll?...`

**Diagnosis**:
- Failures were sparse (single-digit events across multiple days) and self-recovered.
- `signal-api` stayed healthy and continued ingest/poll traffic after each event.
- This matches transient terminal↔network connectivity blips rather than a backend strategy fault.

**Operational impact**:
- No open MT4 positions were left unsynced from this incident window.
- Recent signals remained `no active signal` for XAUUSD during checks, so no missed live XAU order was detected in this window.

**Fix applied in EA releases**:
- Updated MT4 release source logging so transport/HTTP failures are emitted as `WARN` (or `ERROR` when explicitly prefixed), not always `INFO`.
- Files updated:
  - `releases/mt4/executor-ea/releases/SignalExecutor.mq4`
  - `releases/mt4/publisher-ea/releases/SignalBarCollector.mq4`

Related: [[SignalExecutor-Workflow]], [[Algo-Trading-Architecture]]

## OrderSend 130 Invalid Stops Broker Reject (2026-11-20)
**Observed**: 2026-11-20, ACTIVE USDINDEX SHORT H1 14:00Z (str 69) attempted at 14:00:02Z but
`OrderSend failed 130` (invalid stops: entry 103.66, SL 103.9312, TP 103.3888) — broker
rejected the order; signal expected to EXPIRE ~14:05Z unacked. First 130 seen in live logs
(distinct from transport 4014/5203 errors — price levels were rejected, not connectivity).
- SL distance ~27 pips / TP distance ~27 pips on a ~103.66 entry both tripped the broker's
  stops-level; EA v3.17 sent the ticket as computed with no stops-level guard.
- No position opened, no orphan; engine-side signal flow healthy (5/5 other ackables CONSUMED).

**Action**: review DX H1 SL/TP distance vs broker stops-level; consider an EA-side
minimum stops-distance clamp before `OrderSend`.

Related: [[daily-monitor-2026-11-20]], [[LATEST-SUMMARY]]

## Raw JSONL Compaction Starved Strategy Warmup (2026-05-02)
**Observed**:
- Live scope was correct: `XAUUSD,BTCUSD,USDINDEX,WTI,SPX500`.
- `SignalExecutor` was polling all five live symbols and logging `Poll heartbeat: no active signal`, so the MT4 execution path was alive.
- `/api/v1/positions` showed WTI orders acknowledged and synced, proving EA order execution worked when the API published a live signal.
- `/data/signals.jsonl` had been manually reduced with a raw `tail -5000` pattern. Because log records dominated the file tail, the API retained only `486` bars for most symbols and `462` for `USDINDEX`, below the `500`-bar lookback used by `WTI` and `USDINDEX`.

**Fix applied**:
- Added `scripts/backfill-signal-api-bars.mjs` to ingest recent local M1 CSV bars into `POST /api/v1/bars/ingest`.
- Backfilled `1,000` recent M1 bars for all five live symbols, restoring `/healthz` to `store.bars_total=5000`, `series_total=5`.
- Updated daily/debug monitor prompts so raw `tail -5000` compaction is forbidden.

**Runbook rule**:
- Never compact `/data/signals.jsonl` by raw tail count. Any compaction must back up first and preserve at least `1,000` bars per `feed_id/symbol/timeframe`, plus active signals, acknowledgements, positions, and recent logs.
- If API bar warmup is lost while the MT4 collector remains running, restart the collector or run `SIGNAL_API_KEY=<admin-or-publisher-key> node scripts/backfill-signal-api-bars.mjs --limit=1000`.

Related: [[SignalExecutor-Workflow]], [[Algo-Trading-Architecture]], [[Daily Health Check Drift Repairs]], [[signals.jsonl Compaction Ownership Trap]]

## Five-Symbol Live Scope Enabled (2026-04-30)
**Decision**:
- User requested full live instrument coverage for `XAUUSD`, `US500`, `BTCUSD`, `WTI`, and `USDINDEX`.
- Runtime API/MT4 symbol for user-facing `US500` is `SPX500`; this broker feed rejects `US50`, `USA500`, and `US500` in Market Watch.

**Production state**:
- `INSTRUMENTS=XAUUSD,BTCUSD,USDINDEX,WTI,SPX500`
- `COLLECTOR_INSTRUMENTS=XAUUSD,BTCUSD,USDINDEX,WTI,SPX500`
- Runtime ConfigMap `signal-api-strategy` mounted exactly these promoted/live artifacts:
  - `XAUUSD_v2026-03-25-best.pine`
  - `BTCUSD_v2026-04-26-gate-pass.pine`
  - `USDINDEX_v2026-04-26-gate-pass.pine`
  - `WTI_v2026-04-26-gate-pass.pine`
  - `SPX500_v2026-04-16-context-stable.pine`

**Verification**:
- `/healthz` reported all five bars fresh and strategies loaded with `warnings=null`.
- Executor refreshed live instruments at `2026-04-30T01:07:53Z`; subsequent poll requests included all five symbols.
- Local `signal-api/strategy/` stale live-candidate files were removed before widening scope to avoid placeholder or older strategies generating real orders.

Related: [[SignalExecutor-Workflow]], [[Algo-Trading-Architecture]], [[Gate-Pass-Breakthrough-2026-04-26]]

## signal-api Probe Timeout and Monitor Log Noise Fix (2026-05-02)
**Observed**:
- `signal-api` stayed HTTP-healthy but accumulated `7` restarts; Kubernetes events showed repeated readiness/liveness probe timeouts and `NodeNotReady`.
- Previous container logs ended cleanly with `signal-api stopped`, and the last terminated state was `Completed` with exit code `0`, so this was infrastructure/probe sensitivity rather than an app panic.
- `scripts/run-daily-trade-monitor.sh` wrote raw OpenCode JSON event streams into `logs/daily-trade-monitor.log` and `logs/daily-trade-monitor-cron.log`, making cron logs noisy and hard to audit.
- The daily monitor prompt checked `.bars[0].time`, but the API returns bar timestamps as `.bars[0].open_time`; this created false null/staleness findings.

**Fix applied**:
- Updated `signal-api/k8s/deployment.yaml` probes:
  - readiness `/readyz`: `timeoutSeconds=5`, `failureThreshold=6`
  - liveness `/healthz`: `timeoutSeconds=5`, `failureThreshold=6`
- Applied the deployment; the replacement pod rolled out as `1/1 Running` with `0` restarts.
- Changed `scripts/run-daily-trade-monitor.sh` so raw OpenCode JSON goes to `logs/daily-trade-monitor-runs/<run>.log`; the main monitor log now records start/finish and the raw artifact path.
- Updated `prompts/daily-trade-monitor-prompt.txt` to use `open_time`, include `timeframe=M1`, avoid weekend market-closed false failures, and use an explicit PVC helper pod lifecycle for `signals.jsonl` size checks.

**Runbook rule**:
- Do not use `timeoutSeconds=1` for `signal-api` probes on the single-node K3s host; short node stalls can otherwise trigger unnecessary restarts.
- Keep model/tool event streams out of primary cron logs. Store raw agent output in run-scoped debug logs and keep the durable monitor log human-readable.

Related: [[SignalExecutor-Workflow]], [[Algo-Trading-Architecture]], [[Five-Symbol Live Scope Enabled]]

## Strategy Optimization Cron `--print` No-Input Failure
**Observed**: 2026-04-10 to 2026-04-14 in `optimization-cron.log` for `scripts/run-optimization.sh`.
- Error on every cycle: `Input must be provided either through stdin or as a prompt argument when using --print`
- State never advanced (`cycle_count` stayed `0`, `last_run_id` stayed `run-047`)

**Diagnosis**:
- Claude CLI option `--allowedTools` is variadic (`<tools...>`).
- When the script passed the long optimization prompt as the final positional argument, that value was consumed as an extra allowed-tool token instead of prompt input.

**Fix**:
- Feed the prompt via stdin instead of positional arg:
- Updated invocation in `scripts/run-optimization.sh`:
  - From: `... --allowedTools "Bash,Read,Write,Edit,Glob,Grep" "$PROMPT"`
  - To: `... --allowedTools "Bash,Read,Write,Edit,Glob,Grep" < <(printf '%s\\n' "$PROMPT")`

**Verification**:
- The immediate `--print` no-input error no longer appears after this change.
- Subsequent cycle behavior should now be governed by strategy/backtest execution, not CLI argument parsing failure.

**Hardening update (phase 2)**:
- Extracted optimization state lifecycle into `scripts/optimization-state-machine.sh` (read/patch/final-state helpers).
- Added hard timeout guard to `scripts/run-optimization.sh` around Claude invocation:
  - `CLAUDE_TIMEOUT_SECONDS` default `2400` (40 minutes)
  - `CLAUDE_KILL_AFTER_SECONDS` default `30`
  - Uses GNU `timeout` and logs explicit timeout/non-zero warnings.
- Result: a stuck Claude cycle cannot block indefinitely; cron continues to the next scheduled cycle.
- Added timeout/error checkpoint writer in `scripts/run-optimization.sh`:
  - On timeout or non-zero exit, write a structured summary to `optimization-last-run.md`
  - Summary includes instrument, phase, attempted cycle, timeout budget, detail, and next action.

Related: [[Strategy-Optimization-Process]], [[Knowledge-Source-of-Truth]]

## Strategy Optimization Cron Prompt/State Drift (2026-04-23)
**Observed**:
- `optimization-cron.log` duplicated each log line because `scripts/run-optimization.sh` used `tee -a optimization-cron.log` while the crontab also redirected stdout/stderr to the same file.
- The daily job failed before invoking Claude with:
  - `/home/herbert/signal-algo-trade/scripts/run-optimization.sh: line 354: $4: unbound variable`
- `optimization-state.json` drifted back to `current_instrument="XAUUSD"` / `phase="exploratory"` even though the progress board and ledger showed the loop was complete.

**Root causes**:
- The optimization prompt heredoc was unquoted and contained literal price text such as `$4800+` / `$4,800+`. With `set -u`, Bash interpreted `$4` as an unset positional parameter.
- Cron redirection and in-script `tee` both wrote the same stream to the same log file.
- The loop cap had drifted, letting an exhausted `all_done` state reset into another loop without a new data objective.
- API collector discovery returned broker aliases such as `SPX500`; the optimizer must treat those as the canonical `US50` backtest instrument.

**Fix applied**:
- Escaped dollar amounts in the generated Claude prompt.
- Changed runner logging so it writes once when cron already redirects to `optimization-cron.log`, while preserving tee behavior for manual runs.
- Restored `MAX_LOOP_ITERATIONS=4` as the default guard and added a cap exit path that writes `optimization-last-run.md` instead of invoking Claude.
- Normalized `optimization-state.json` to `phase="all_done"`, `current_instrument=null`, `last_run_id="run-098"`, and `WTI` skipped for insufficient multi-regime history.
- Added alias canonicalization: `SPX500`, `SPX500USD`, `USA500`, and `US500` map to `US50` for optimization state/catalog purposes.
- Preserved non-file skip reasons so WTI is not unskipped merely because a CSV and runner exist.

**Workflow rule**:
Do not let the cron refit completed windows blindly. Restart optimization only after new multi-regime data, a documented framework change, or an explicit research objective. On restart, follow [[Strategy-Optimization-Process]] and update the graph-linked memory notes.

Related: [[Strategy-Optimization-Process]], [[Algo-Trading-Architecture]], [[Knowledge-Source-of-Truth]]

## Collector vs Live Instrument Scope Split
**Observed**: Backtest/data expectations required multi-symbol collection (`WTI`, `BTCUSD`, `USDINDEX`, `US50`) while live trading had to remain restricted to promoted symbols (`XAUUSD`).

**Root cause**:
- `SignalBarCollector` and `SignalExecutor` both consumed `GET /api/v1/instruments`.
- With `INSTRUMENTS=XAUUSD`, collector only uploaded `XAUUSD`; non-live symbols stayed stale/missing in chart/backtest pipelines.

**Fix (2026-04-15)**:
- Added `COLLECTOR_INSTRUMENTS` support in `signal-api` config.
- `GET /api/v1/instruments` is now role/scoped:
  - Publisher key defaults to `scope=collector`
  - Consumer key defaults to `scope=live`
  - Explicit `?scope=collector|live` supported
- `POST /api/v1/bars/ingest` now allows collector-only symbols while skipping signal generation when the symbol is not in live `INSTRUMENTS` (`live_strategy_enabled=false`).

**Operational scripts added**:
- `scripts/sync-signal-api-bars-to-csv.mjs`:
  - Pulls bars from `/api/v1/bars/history` and merges into local MT4-format CSV files used by tradingchart runners.
- `scripts/verify-tradingchart-e2e.mjs`:
  - Verifies collector/live instrument scopes, symbol bar freshness, sync step, and optional smoke backtests.

**Current runtime note**:
- Live rollout completed on 2026-04-15 with collector scope enabled for `XAUUSD,BTCUSD,USDINDEX,WTI,US50,USA500,US500,SPX500,SPX500USD`.
- Broker symbol mapping for US index: `US50`/`USA500`/`US500` were rejected by MT4 Market Watch, but `SPX500` is valid and now feeds the US50 backtest CSV via alias mapping in sync/E2E scripts.

## signal-api Registry Migration + RollingUpdate Lock Contention
**Observed (2026-04-15)**:
- `signal-api` image was still on Docker Hub while cluster standard is `registry.nexvision.cc`.
- Rollout stalled with repeated liveness/readiness failures and `exitCode=2` when old/new pods overlapped.

**Root cause**:
- Single-replica `Deployment` used `RollingUpdate`, which briefly runs both old and new pods.
- Both pods mount the same `signal-api-data` volume and the new process can fail before binding `:8080` when overlap causes startup contention.

**Fix**:
- Pushed image to `registry.nexvision.cc/8nite/signal-api:20260415-133540`.
- Updated live deployment image to registry path.
- Set deployment strategy to `Recreate` to prevent old/new overlap on future releases.
- Synced manifest in repo:
  - `signal-api/k8s/deployment.yaml` image -> `registry.nexvision.cc/8nite/signal-api:20260415-133540`
  - `imagePullPolicy` -> `IfNotPresent`
  - `strategy.type` -> `Recreate`

**Verification**:
- Deployment healthy: `1/1` ready on `registry.nexvision.cc/8nite/signal-api:20260415-133540`.
- Tradingchart E2E verification passed for `XAUUSD,BTCUSD,USDINDEX,WTI,US50` after rollout.

Related: [[Algo-Trading-Architecture]], [[SignalExecutor-Workflow]]

## USA500 Start-Date Anchoring (LB=500) and Context-Stable Repair
**Observed (2026-04-16)**:
- USA500 baseline (`v2026-03-26-initial`) produced contradictory results on the same April shock region:
  - `2025-04-01 -> 2025-09-30`: `N=15`, `PF=3.41`
  - `2025-03-02 -> 2026-04-16`: `N=2`, `PF=2.39`
- The full-year run kept only the first two Apr 4 shorts and suppressed the remaining Apr 7–10 sequence.

**Root cause (behavioral)**:
- The strategy with `Lookback Bars (N)=500` is path-sensitive to pre-April context, causing start-date anchored signal selection.
- This is not a runner capability issue; `run-usa500-backtest.mjs` supports `--input` and `--script`.

**Repair candidate**:
- Created `releases/pine/USA500/v2026-04-16-context-stable/tradingview-script.pine`.
- Change: `Lookback Bars (N)` default `500 -> 200`.
- Result profile became stable across windows:
  - 2wk (`2025-04-01 -> 2025-04-14`): `N=13`, `PF=1.05`, `Net=10.14`
  - 6mo (`2025-04-01 -> 2025-09-30`): `N=13`, `PF=1.05`, `Net=10.14`
  - 1yr (`2025-03-02 -> 2026-04-16`): `N=13`, `PF=1.05`, `Net=10.14`

**Status**:
- Start-date anchoring fixed; candidate remains **research-only** (edge too weak for promotion).

Related: [[Strategy-Optimization-Process]]

## WTI Backtest Window Mismatch (Preset vs Available Data)
**Observed (2026-04-16)**:
- `run-wti-backtest.mjs` preset windows (`2wk/1mo/2mo`) are anchored to Apr 2025.
- Current synced WTI CSV starts at `2026-04-01`, so preset `2wk` initially returned `No bars loaded`.

**Implication**:
- WTI optimization currently needs explicit custom windows (e.g. `2026-04-01 -> 2026-04-16`) until longer history is collected.

**Current WTI state**:
- Baseline candidate `wti-2026-04-16-a` (Phase 2): `N=170`, `PF=0.56`.
- Best repair branch `wti-2026-04-16-b` (retest on + long-only): `N=34`, `PF=0.88`.
- Not promoted yet; remain research-only until PF >= 1.0 on longer history.

Related: [[Strategy-Optimization-Process]]

## Live Instrument Scope Regression + Collector Alias Noise (2026-04-16)
**Observed**:
- MT4 execution records showed fresh non-XAU tickets on 2026-04-16 (WTI/BTCUSD/USDINDEX), including latest WTI ticket `246960721`.
- Live deployment had drifted to `INSTRUMENTS=XAUUSD,WTI,BTCUSD,USDINDEX` while mounted strategy set still contained placeholder scripts (`WTI_v2026-04-02-placeholder.pine`, `USDINDEX_v2026-03-29-close-acceptance.pine`).
- Collector logs emitted repeated errors each minute:
  - `Cannot select symbol US50 in Market Watch.`
  - `Cannot select symbol USA500 in Market Watch.`
  - `Cannot select symbol US500 in Market Watch.`

**Root cause**:
- Runtime scope drift re-enabled non-promoted live symbols.
- `COLLECTOR_INSTRUMENTS` still contained broker-invalid aliases (`US50`,`USA500`,`US500`) even though `SPX500` is the broker-valid feed symbol for US index collection.

**Fix applied (2026-04-16)**:
- Updated `signal-api/k8s/deployment.yaml` and applied rollout:
  - `INSTRUMENTS="XAUUSD"` (re-lock live execution scope)
  - `COLLECTOR_INSTRUMENTS="XAUUSD,BTCUSD,USDINDEX,WTI,SPX500,SPX500USD"` (removed invalid aliases)
- Patched MT4 release sources so instrument refresh replaces the tracked symbol list (preserving state for still-valid symbols) instead of append-only merge:
  - `releases/mt4/publisher-ea/releases/SignalBarCollector.mq4`
  - `releases/mt4/executor-ea/releases/SignalExecutor.mq4`
- Why this patch was needed:
  - Existing EAs keep stale symbols forever after scope shrink, so API scope updates alone do not prune removed symbols until EA restart.
- Verified post-rollout:
  - `GET /api/v1/instruments?scope=live` returns only `XAUUSD`
  - `GET /api/v1/instruments?scope=collector` returns `XAUUSD,BTCUSD,USDINDEX,WTI,SPX500,SPX500USD`
  - `SignalBarCollector` no longer receives `US50/USA500/US500` from API scope.
  - Existing running EAs may still emit stale-symbol logs until they refresh/restart on patched source.
  - Ingest logs show non-XAU symbols continue collection with `live_strategy=false`

> [!important]
> Keep live scope pinned to promoted symbols only. Collector breadth must not imply live trade eligibility.

Related: [[SignalExecutor-Workflow]], [[Algo-Trading-Architecture]], [[Knowledge-Source-of-Truth]]

## Daily Health Check Drift Repairs (2026-04-27)
**Observed**:
- `signal-api` was healthy but had restart count `13`; the last terminated state was `Completed` with exit code `0`, not OOMKilled or CrashLoopBackOff.
- `signals.jsonl` exceeded the size guard at `56,574` lines / `21.0M`.
- Live scope had drifted to `INSTRUMENTS=XAUUSD,SPX500`, causing SPX500 executor polls and live strategy evaluation.
- `scripts/run-optimization.sh` defaulted `MAX_LOOP_ITERATIONS` to `5` and used `local` in top-level script flow, producing `local: can only be used in a function` when all instruments were done.

**Fix applied**:
- Compacted `/data/signals.jsonl` to the latest `5,000` lines after creating a PVC backup (`signals.jsonl.bak-20260427T050436Z`).
- Restored live scope in `signal-api/k8s/deployment.yaml` and Kubernetes to `INSTRUMENTS=XAUUSD`; collector scope remains `XAUUSD,BTCUSD,USDINDEX,WTI,SPX500`.
- Restored `MAX_LOOP_ITERATIONS=4` and replaced the invalid top-level `local` with a normal assignment.

**Verification**:
- New `signal-api` pod rolled out `1/1 Running` with `0` restarts.
- `/api/v1/instruments?scope=live` returns only `XAUUSD`; SPX500 polls are ignored as non-live.
- `signals.jsonl` rechecked at `5,037` lines / `1.9M`.
- Optimization runner exits cleanly at `all_done` because loop `5` would exceed `MAX_LOOP_ITERATIONS=4`.

Related: [[SignalExecutor-Workflow]], [[Algo-Trading-Architecture]], [[Strategy-Optimization-Process]]

## signals.jsonl Compaction Ownership Trap (2026-04-29)
**Observed**:
- Daily health check found `/data/signals.jsonl` at `56,314` lines / `21.4M`, above the manual compaction threshold.
- A BusyBox PVC compaction pod reduced the file to `5,000` lines / `1.9M`, but recreated it as `root:root` mode `0644`.
- `signal-api` runs from `gcr.io/distroless/static-debian12:nonroot` as UID/GID `65532`, so append-backed endpoints started returning HTTP `400` for `/api/v1/bars/ingest` and `/api/v1/logs`.

**Fix applied**:
- Restore file ownership after compaction:
  - `chown 65532:65532 /data/signals.jsonl`
  - `chmod 664 /data/signals.jsonl`

**Verification**:
- Fresh `/api/v1/bars/ingest` calls recovered to HTTP `201`.
- `XAUUSD` live bar ingestion resumed with `live_strategy=true`.
- Fresh `/api/v1/logs` calls recovered to HTTP `201`.

**Runbook rule**:
- Any PVC compaction using a root BusyBox container must either preserve ownership or immediately reset `/data/signals.jsonl` to `65532:65532` before considering the fix complete.

Related: [[Algo-Trading-Architecture]], [[SignalExecutor-Workflow]], [[Daily Health Check Drift Repairs]]

## Consumer Instrument Scope Bypass (2026-04-29)
**Observed**:
- `SignalExecutor` was healthy and polling, but no MT4 orders executed.
- `signal-api` history showed `signals_total=0`; recent XAUUSD ingests logged `signals_generated=0`.
- Executor logs alternated `no active signal for XAUUSD` and `no active signal for SPX500`.
- API logs warned every poll cycle: `poll request for non-live symbol ignored` for `SPX500`.

**Diagnosis**:
- The active XAUUSD strategy did not fire on recent live bars. Local replay of the last `1,000` XAUUSD bars also produced `0` trades; lowering `Min Breakout Distance (%)` generated losing trades, so the no-trade result was not an execution failure.
- A stale/older executor path could request collector instruments with a consumer key, then poll collector-only symbols such as `SPX500` on the live execution endpoint.

**Fix applied**:
- Hardened `GET /api/v1/instruments` so role determines scope:
  - publisher key -> collector scope
  - consumer key -> live scope
  - admin key -> explicit `scope=collector|live`
- Updated MT4 release sources:
  - `SignalExecutor.mq4` requests `/api/v1/instruments?scope=live`
  - `SignalBarCollector.mq4` requests `/api/v1/instruments?scope=collector`
- Demoted the non-live poll guard log from WARN to DEBUG so stale SPX polls do not create production warning noise while still returning no signal.
- Deployed `signal-api` image `registry.nexvision.cc/8nite/signal-api:20260429-scope-fix2`.
- Restarted `mt4-safe-algo`; after recompiling/updating the running EA from the release source, executor polls changed from `XAUUSD` + `SPX500` to `XAUUSD` only at `2026-04-30T00:42:53Z`.

**Runbook rule**:
- Live execution keys must never receive collector-only symbols, even when a stale EA explicitly asks for collector scope. Keep collector breadth separate from live trade eligibility.

Related: [[SignalExecutor-Workflow]], [[Algo-Trading-Architecture]]

## KB refresh runbook (graphify no-key incremental, verified 2026-11-09)

- Session CWD is the repo root; the live graph lives in `memory/graphify-out/`
  (1500 nodes 2026-11-09), NOT the stale repo-root `graphify-out/` (abandoned
  optimization experiment — do not merge into it).
- `memory/graphify-out/manifest.json` keys are repo-root-relative
  (`memory/...`). `detect_incremental(Path('memory'))` re-anchors them to
  `memory/memory/...` (every file flags new) and CWD=`memory` + root=`.` does
  the same — so detect the changed set by mtime/hash diff instead, and merge
  with `build_merge(..., root='.')`.
- Never run headless `graphify extract` on docs on this host (400
  MissingSessionID, empty graph). Semantic extraction = host agent inline per
  `references/extraction-spec.md` (absolute `source_file`, deterministic
  `{stem}_{entity}` ids), then `build_merge` (replace-on-re-extract),
  re-cluster with label inheritance, regenerate report + `graph export html`,
  stamp via `_stamped_manifest_files` + `save_manifest(root='.')`, cost note.
- Replacement drops ALL prior nodes with that `source_file`: a re-extracted
  file must cover its whole durable content or the shrink-guard refuses the
  write and older nodes are lost.
- No transcript was supplied for the 11-09 refresh (empty source) — nothing
  distilled; the 11-09 monitor/handoff distillation already in the tree from
  the live session was verified (frontmatter, [[wikilinks]], no secrets) and
  the graph was brought current to it.

Related: [[Knowledge-Source-of-Truth]], [[LATEST-SUMMARY]], [[daily-monitor-2026-11-09]]
