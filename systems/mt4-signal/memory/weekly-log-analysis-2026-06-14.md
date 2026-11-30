---
date_modified: 2026-06-14
tags: [weekly-analysis, log-review, profit-improvement, signal-flow, deployment-risk]
status: complete
related: [LATEST-SUMMARY, daily-monitor-observations, daily-monitor-2026-05-25, daily-monitor-2026-05-26, daily-monitor-2026-05-27, deployment-2026-05-28, deployment-dynamic-lot-sizing-2026-06-02, dynamic-lot-sizing-2026-06-02, ea-risk-cap-wti-block-2026-06-02, h1-strategy-starvation-2026-06-02, signal-api-hardening-2026-05-30, monthly-3pct-optimization-2026-05-27, strategy-optimization-methodology]
---

# Weekly Log Analysis — 2026-06-08 to 2026-06-14

Window: Mon 6/8 to Sun 6/14. Analyzed:
- `logs/daily-trade-monitor.log` (5 daily monitor runs, Mon-Fri)
- `logs/codex-system-debug/202606{08..12}-010001/final-message.txt` + LATEST-SUMMARY.md (5 system health runs)
- `logs/daily-trade-monitor-runs/202606{08..12}-{09,13}0001.log` (10 monitor agent sessions)
- `optimization-cron.log` (Jun 13, Jun 14 entries)
- `backtest-ledger.csv` (no new entries this week)
- `signal-api/strategy/*.pine` (file system)

## Headline

System is **stable but not trading at full potential**. One 8h outage (Thu 6/12), one critical deployment landmine (3 unreviewed strategy files in repo), and one chronic signal-flow anomaly ("0 published" pattern) that may be silently dropping trades.

## Issues by Severity

### P1 — Strategy File Drift in Repo (DEPLOYMENT LANDMINE)

**3 new `.pine` files added 2026-06-08 with NO memory note, NO backtest evidence, NO optimization state entry:**
- `signal-api/strategy/BTCUSD_v2026-06-08-m1-relaxed.pine` — MinTP 0.70% → 0.05%, both directions (was H1 shorts-only, MinTP 0.70%)
- `signal-api/strategy/SPX500_v2026-06-08-m1-session-fix.pine` — shorts-only → both, MinTP 0.60% → 0.20%
- `signal-api/strategy/USDINDEX_v2026-06-08-m1-relaxed.pine` — shorts-only → both, MinTP 0.10% → 0.03%

**Risk**: `signal-api/internal/strategy/runtime/runtime.go:90` uses `chosen := strategies[len(strategies)-1]` — alphabetically the new "m1-relaxed" files **win** for 3 of 5 symbols on the next configmap rollout. The warning is exposed via `GET /api/v1/instruments?scope=live` (warnings field) but no daily monitor has checked it.

**Currently latent**: Running pod uses May 29 ConfigMap set (`registry.nexvision.cc/8nite/signal-api:enriched-logs-20260611`), so the new files are NOT active. They become dangerous on the next deploy.

**Fix**: Delete or move to `releases/pine/_rejected/` until backtested. **Highest-ROI action this week — costs 1h, prevents catastrophic silent deploy.**

### P1 — XAUUSD Signal Starvation (highest live-PnL impact)

Across all 5 daily-trade-monitor runs, XAUUSD generated 1-2 signals/cycle vs WTI's 20-30. By 6/13, XAUUSD had been silent 1.7 days. XAUUSD is the **highest-conviction live instrument** (1yr PF=2.21, 67% WR, longs-only — see `strategy-progress.md` line 91).

**Root cause**: M1 strategy with LB=200, ConfirmBars=3 is structurally low-frequency (shock-event-only per `optimization-state.json` XAUUSD loop5_finding). Per `daily-monitor-observations.md`, this is a known property, not a regression.

**Fix candidates** (need explicit user decision):
- Lower `MinTP` from 0.20% → 0.15% (one extra signal/day on avg)
- Add M5 timeframe to bar set
- Accept current profile (regime mismatch in 2026 trending market)

### P2 — "0 Published" Pattern (chronic)

Every daily monitor this week shows `published=0` for all 5 symbols with 30+ candidates generated. The engine log line at `server.go:374` logs `signals=N, published=M, risk_skipped=R, session_skipped=S` but **does NOT log `too_old_skipped` or `expired_skipped`**. Inference: candidates exit via `store.Publish()` → `ErrSignalTooOld` / `ErrSignalExpired` path, never reaching `newSignals`.

**Likely root cause**: Engine scans full 5000-bar history and emits signals on historical bars. Each subsequent bar ingest re-scans and tries to re-publish the same fingerprint, which is "too old" by the time it reaches `store.Publish()`. The `lastSignalTime` pointer in `server.go:339-342` then advances correctly, but the actual store.Publish never happens.

**Trade impact**: Hard to quantify. Some real short-window opportunities may be silently dropped. Most are caught by fingerprint dedup, but a few slip through and are mis-classified as "too old".

**Fix**: 
- Short-term (30min): add `too_old_skipped` and `expired_skipped` to the engine log line so the daily monitor can see the actual reason
- Long-term (4-6h): modify `srbreakout.GenerateSignals` to only emit signals on the latest bar, not historical bars. Requires full backtest regression.

### P2 — WTI risk_skipped=32 (one-off, explained)

6/11 monitor reported "WTI risk_skipped=32 per cycle". Root cause: when the previous cycle's WTI signal was published, the `lastSignalTime` pointer advances, and the next cycle's 30 candidates all fail the `min_signal_interval` check (`internal/config/config.go:51` default 120s). This is **correct behavior**, not a bug. 1 trade per ~2-3 min is normal for WTI.

### P3 — 8h Outage on Thu 6/12 (file ownership drift)

- **Incident window**: 2026-06-12T05:03Z to 13:03Z UTC
- **Root cause**: `signals.jsonl` was owned by root (UID 0) after the app's internal backup rotation; container runs as UID 65532. All bar ingests failed with permission denied.
- **Fix applied**: `chown 65532:65532` + pod restart (~30s recovery).
- **Trade impact**: ~8h of bar ingests lost during London/NY overlap. Likely 1-3 missed signals.
- **Recurrence risk**: HIGH. The app's backup rotation recreates the file under root. `signal-api/internal/store/file_store.go` backup function should `os.Chown` to the running UID, or use `os.OpenFile` with mode bits that survive the rename.

### P3 — signals.jsonl Chronic Bloat (50-73MB, 3-4× over threshold)

3 compactions this week (6/8, 6/9, 6/12). Each reduces 60→53MB. Growth rate: ~1.2MB/day. Recommendation: reduce `LOG_RETENTION_HOURS` from 120 to 72 in signal-api config.

## Profit-Improvement Roadmap (ordered by impact/cost)

| # | Action | Est. profit impact | Cost | Risk |
|---|---|---|---|---|
| 1 | Verify 3 new `*_v2026-06-08-m1-*.pine` files have backtest evidence before deploying (or delete) | High (avoids silent bad deploy) | 1h | None — research only |
| 2 | Push MT4 EA v2.08 (dynamic lots) — still pending manual broker-side deploy | High (WTI 1% cap unlock) | Manual out-of-band | None |
| 3 | Add per-cycle `too_old_skipped` / `expired_skipped` to engine log line | Medium (clarifies P2) | 30min | Low |
| 4 | Fix file ownership drift in backup rotation | Medium (prevents 8h-class outages) | 1h | Low |
| 5 | Generate signals only on the latest bar (eliminate 0-published noise) | High | 4-6h code + full backtest | Medium |
| 6 | Lower XAUUSD `MinTP` 0.20% → 0.15% (more XAUUSD signals) | High | 4h 1wk backtest | Medium |
| 7 | Reduce `LOG_RETENTION_HOURS` 120 → 72 | Low operational | 5min + redeploy | Low |

**Single highest-ROI action is #1** (verify/delete the 3 new files).

## What's Working Well

- 5 live instruments producing signals
- ~7-10 trades/day executed by EA, all ACKed with valid tickets
- WTI strategy firing correctly (98-30 shorts/cycle, dominant symbol)
- SPX500 producing (LONG ticket #248180907 at 16:15Z on 6/12)
- XAUUSD's 6/11 LONG signal was placed and closed within 3 seconds
- Auto-recovery on 6/12 outage worked (~30s to pod restart)
- K8s pod stable: 1/1 Running, 0 restarts for 2d17h as of 6/11

## Pending Decisions (need user input)

1. **3 new strategy files**: delete (no backtest evidence), archive to `releases/pine/_rejected/`, or run backtests?
2. **XAUUSD MinTP relaxation**: worth backtesting, or accept current shock-event-only profile?
3. **MT4 EA v2.08 push**: still pending manual deploy to broker terminal (per `memory/LATEST-SUMMARY.md`). This is the biggest live PnL lever — without it, WTI 1% risk cap forces 0.07 lots instead of dynamic 1% sizing.
