---
date_modified: 2026-06-14
tags: [deployment, signal-api, hardening, weekly-fixes, postmortem]
status: deployed
related: [LATEST-SUMMARY, weekly-log-analysis-2026-06-14, signal-api-hardening-2026-05-30, deployment-2026-05-28, deployment-dynamic-lot-sizing-2026-06-02, ea-risk-cap-wti-block-2026-06-02, h1-strategy-starvation-2026-06-02, daily-monitor-observations]
---

# Weekly Fixes Deployment — 2026-06-14

**Image**: `registry.nexvision.cc/8nite/signal-api:weekly-fixes-20260614`
**Pod**: `signal-api-79fb98584d-jrndv` (rolled out 2026-06-15T02:47Z UTC)
**Replaces**: `enriched-logs-20260611` (which had the 6/12 outage)
**Source analysis**: `memory/weekly-log-analysis-2026-06-14.md`

## What was fixed

### P1 — Strategy File Drift in Repo → DEPLOYMENT LANDMINE FIXED

3 unreviewed `.pine` files were in `signal-api/strategy/` since 2026-06-08 with no backtest evidence, no memory note, no optimization state entry. Moved to archive:

- `signal-api/strategy/` → `releases/pine/_rejected/2026-06-08-m1-relaxed-attempt/`:
  - `BTCUSD_v2026-06-08-m1-relaxed.pine`
  - `SPX500_v2026-06-08-m1-session-fix.pine`
  - `USDINDEX_v2026-06-08-m1-relaxed.pine`

- Created `releases/pine/_rejected/2026-06-08-m1-relaxed-attempt/README.md` documenting the rejection and the proper workflow for any future M1 relaxation attempt.
- Updated `signal-api/strategy/README.md` to reinforce "exactly one file per symbol" with explicit warning about the loader's "alphabetically-last wins" behavior at `internal/strategy/runtime/runtime.go:90`.

**Verification**: `GET /api/v1/instruments?scope=live` now returns `"warnings": null`. Image contains exactly 5 production strategies.

### P2 — "0 Published" Pattern → DIAGNOSED & LOG FIXED

**Confirmed root cause** (post-deploy): The engine was generating 30+ signals/cycle per symbol, all classified as `too_old_skipped` because the engine scans the full 5000-bar history and emits signals on historical bars that fail the 24h `MaxSignalAge` check at `store.Publish()`.

Test after deploy: `POST /api/v1/bars/ingest` for XAUUSD returned `"generated_total": 2, "too_old_skipped": 2, "newly_published": 0`. This is the diagnostic gap the daily monitor was missing.

**Fix applied** (low-risk, ~30min):
- `signal-api/internal/api/server.go:374` — engine log line now includes `duplicate_skipped=`, `expired_skipped=`, `too_old_skipped=` fields. Daily monitor can now distinguish skip reasons.
- Added test `TestEngineLogLineExposesAllSkipCounters` in `signal-api/internal/api/server_test.go` as a regression guard.

**Followup** (deferred — not deployed in this image): modify `srbreakout.GenerateSignals` to only emit signals on the latest bar. Requires full backtest regression. Not blocking — the diagnostic is now in place.

### P3 — File Ownership Drift → SELF-HEALING DEPLOYED

**Fix applied** (two layers):
1. **Startup self-heal** at `signal-api/internal/store/file_store.go:128-145` — after `load()`, if the data file exists but is owned by a different UID/GID than the running process, `os.Chown` it. This prevents the 8h outage pattern from recurring.
2. **Compact-time chown** at `signal-api/internal/store/file_store.go:1590-1595` — after every `compact()` rename, ensure the new file is owned by the running process. Best-effort; errors on FUSE filesystems are logged but not fatal.

Both use `os.Chown` with the running process's `os.Getuid()`/`os.Getgid()`, so the fix is correct for both root and nonroot deployments. Errors are non-fatal and logged to stderr.

### P3 — Log Retention 120h → 72h

`signal-api/internal/store/file_store.go:23` — `const logRetention = 3 * 24 * time.Hour`. Reduces signals.jsonl steady-state from 50-60MB to ~35-40MB based on observed growth rate (1.2MB/day, 5d → 3d).

**Verification**: `GET /api/v1/admin/state` now returns `"log_retention":"72h0m0s"`.

## What was NOT fixed (deferred)

| Item | Why deferred | Owner |
|---|---|---|
| XAUUSD MinTP relaxation 0.20% → 0.15% | Needs 1wk backtest; structural regime question (2026 trending vs 2025 shock) | User decision |
| MT4 EA v2.08 (dynamic lots) push | Out-of-band manual deploy to broker terminal | User (out-of-band) |
| Engine-only-on-latest-bar refactor | Needs 4-6h code change + full backtest regression | Future iteration |
| "0 published" → real signal fix | Now diagnosable; root cause is the historical-bar scan | Future iteration |

## Validation

- Build: `docker build` succeeded, 19 steps, no warnings
- Tests: `go test -count=1 ./...` — all packages pass (`internal/api`, `internal/risk`, `internal/store`, `internal/strategy/runtime`, `internal/strategy/srbreakout`)
- New test `TestEngineLogLineExposesAllSkipCounters` — PASS
- Pod rollout: `kubectl rollout status` succeeded, 1/1 Ready
- Live verification:
  - `log_retention: 72h0m0s` ✓
  - `warnings: null` (no duplicate strategy files) ✓
  - `strategies.symbols: [BTCUSD, SPX500, USDINDEX, WTI, XAUUSD]` — all 5 ✓
  - Bar ingest returns correct skip counters ✓
  - All 5 symbols' collector + executor agents reporting healthy ✓

## Rollback

If issues arise: `kubectl set image deployment/signal-api signal-api=registry.nexvision.cc/8nite/signal-api:enriched-logs-20260611 -n algotrade`

The previous image did not have the chown self-heal; if the 6/12 outage pattern recurs with the new image, the chown fix is the first thing to investigate. The pod runs as UID 65532 (distroless nonroot), so the fix targets exactly that case.
