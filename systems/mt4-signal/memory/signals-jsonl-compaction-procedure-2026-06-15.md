---
title: signals.jsonl Structured Compaction Procedure (2026-06-15)
date_modified: 2026-06-19
tags:
  - operations
  - signal-api
  - store
  - compaction
  - procedure
  - cronjob
  - automation
status: validated
related: [Troubleshooting-and-Known-Issues, weekly-log-analysis-2026-06-14, deployment-weekly-fixes-2026-06-14, backtest-direction-findings-2026-06-18]
---

# signals.jsonl Structured Compaction Procedure (2026-06-15)

**Use when**: `signals.jsonl` exceeds 10MB / 10,000 lines (current threshold from CLAUDE.md).
**DO NOT use**: raw `tail -5000` — destroys bar warmup needed by 500-bar lookback strategies (see `Troubleshooting-and-Known-Issues` "Raw JSONL Compaction Starved Strategy Warmup 2026-05-02").

## Validated Procedure (last applied 2026-06-15 14:10Z UTC)

Reduced 90,300 lines / 32.6MB → 12,180 lines / 4.5MB (86% reduction) with no functional regression.

### Step 1: Backup (CRITICAL — non-recoverable without this)

```sh
# Use a busybox pod with the signal-api-data PVC mounted
kubectl run -n algotrade backup-jsonl --image=busybox --restart=Never --overrides='{...}'
# Inside: cp /data/signals.jsonl /data/signals.jsonl.backup.$(date -u +%Y%m%dT%H%M%SZ)
# Verify with md5sum
```

Backup file naming: `signals.jsonl.backup.YYYYMMDDTHHMMSSZ` (UTC ISO 8601 basic).
MD5 must match between source and backup before proceeding.

### Step 2: Scale signal-api to 0

The pod holds an open file handle and writes append-only. Must stop before file replacement.

```sh
kubectl scale deployment -n algotrade signal-api --replicas=0
kubectl wait --for=delete pod -n algotrade -l app=signal-api --timeout=60s
```

### Step 3: Apply compaction

Use the script at `/tmp/opencode/apply-compact.sh` (or equivalent). Rules:

- **bars**: keep last 1000 per (symbol, timeframe) bucket
- **signals** (signal_published, signal_acknowledged): keep ALL
- **positions** (position_upserted): keep ALL
- **logs** (log_entry): keep last 1 hour only (use awk with mktime on the timestamp)
- **other types**: keep ALL

Output: same JSONL format, can be `mv` directly over `/data/signals.jsonl` (atomic).

```sh
mv /tmp/opencode/compacted.jsonl /data/signals.jsonl
```

### Step 4: Scale back to 1

```sh
kubectl scale deployment -n algotrade signal-api --replicas=1
kubectl wait --for=condition=ready pod -n algotrade -l app=signal-api --timeout=120s
```

### Step 5: Verify

- Pod Ready, 0 restarts
- New pod reports `bars_total=1000+` per symbol on first scan
- Bars still ingesting (check `/api/v1/bars/history?limit=1`)
- Executor polling all 5 symbols
- Any open positions from before the restart still present (they're in the compacted file)

## Why this works

The compaction preserves 1000 bars per (symbol, timeframe) bucket which is sufficient warmup for all current strategies:
- WTI M1: lookback=500 — 1000 bars is 2x warmup ✓
- XAUUSD M1: lookback=200 — 1000 bars is 5x warmup ✓
- SPX500 M1: lookback=100 — 1000 bars is 10x warmup ✓
- All strategies resume normally on pod restart

The 1-hour log retention keeps the most operationally relevant context (errors, recent trade activity) while reducing the file from ~56k log entries (62% of the file) to ~1.5k.

## Compaction Time

- 90k → 12k lines: ~25 seconds in busybox + awk
- Total procedure (including pod restart): ~3 minutes
- Brief 503 errors in executor logs during pod restart window (~10 seconds)

## Rollback

If the new pod fails to start or bars are missing:
1. `kubectl scale deployment -n algotrade signal-api --replicas=0`
2. `cp /data/signals.jsonl.backup.YYYYMMDDTHHMMSSZ /data/signals.jsonl`
3. `kubectl scale deployment -n algotrade signal-api --replicas=1`

## Frequency

Per CLAUDE.md flag threshold: 10MB / 10k lines.
Observed growth rate: 1.2MB/day baseline, **faster during active markets** —
on 2026-06-19 the file grew ~3MB in 7 hours after a compaction to 7MB (reached
9.9MB by 07:13 UTC). Treat 1.2MB/day as a floor; expect 15–25MB/week.
Recommended cadence: weekly compaction — **now automated** (see below).

## Automation — `signals-compactor` CronJob (added 2026-06-19)

The manual procedure above is now automated as a k8s CronJob. It runs every
**Sunday 04:00 UTC** (= Sat 23:00 ET / Sun 11:00 SGT — markets mostly closed).

**Source of truth**: `scripts/signals-compactor.yaml` (5 resources: SA, Role,
RoleBinding, ConfigMap with both scripts embedded, CronJob). The standalone
scripts live at `scripts/cron-compact-signals.sh` and `scripts/cron-compact-run.sh`.

**How it works** (matches the manual SOP exactly):
1. `cron-compact-run.sh` scales signal-api to 0.
2. Runs `cron-compact-signals.sh` against the PVC-mounted file.
3. `trap restore EXIT` guarantees signal-api is scaled back to 1 — even on
   failure, kill, or activeDeadlineSeconds timeout. This is the key safety net.
4. The compact script itself: backs up + MD5-verifies → compacts (same rules as
   the manual procedure) → sanity-checks the output → atomically `mv`s into place
   → prunes old backups beyond KEEP_BACKUPS (default 4 = ~4 weeks retained).

**Safety properties**:
- **Skips** if file < MIN_BYTES (5MB) AND < MIN_LINES (10k) — no pointless downtime.
- **Aborts** (live file untouched) if backup MD5 mismatches or compacted output
  looks broken (<100 lines).
- **No retry**: `backoffLimit: 0`. A failed run leaves signal-api restored via
  trap; retrying would scale down twice. Investigate logs, then
  `kubectl create job --from=cronjob/signals-compactor` to re-run manually.
- **TZ=UTC** forced in the script — `mktime` honors the process TZ and the file
  timestamps are UTC. Without this, log retention drifts by the host TZ offset
  (discovered during testing on an EDT host — bug would have kept 4h extra logs).
- **Node-locked** to `mail.nexvision.cc` (the RWO PVC is bound there).

**Manual operations**:
```sh
# Check status / last run
kubectl get cronjob -n algotrade signals-compactor
kubectl get jobs -n algotrade | grep signals-compactor

# Trigger a run immediately (still respects the scale-down ~1min outage)
kubectl create job -n algotrade signals-compactor-manual --from=cronjob/signals-compactor

# Watch a run live
kubectl logs -n algotrade job/signals-compactor-manual -f

# Rollback if a run ever corrupts the file (backups are in the PVC)
kubectl scale deployment -n algotrade signal-api --replicas=0
# (via busybox pod) cp /data/signals.jsonl.backup.<TS> /data/signals.jsonl
kubectl scale deployment -n algotrade signal-api --replicas=1
```

**Image**: `bitnami/kubectl:latest` (has `sh` + `awk` + `kubectl`, defaults to
UTC). Verified pullable in this cluster. Avoids the distroless signal-api image
(no shell) and registry.k8s.io/kubectl (also distroless).

**Verified 2026-06-19**: RBAC (SA can scale signal-api, nothing else),
ConfigMap mount, PVC mount on the right node, skip-path, and the standalone
compaction logic (12000→6000 bars across 6 buckets, logs pruned to last 1h).
Not yet exercised end-to-end with a real scale-down — first real run is
**Sun 2026-06-21 04:00 UTC**. Check `kubectl get jobs -n algotrade` that morning.

## Related

- CLAUDE.md — operation doctrine, daily-trade-monitor protocol
- Troubleshooting-and-Known-Issues.md "Raw JSONL Compaction Starved Strategy Warmup (2026-05-02)" — why `tail -5000` is forbidden
- deployment-weekly-fixes-2026-06-14.md — log retention reduced to 72h to slow growth
