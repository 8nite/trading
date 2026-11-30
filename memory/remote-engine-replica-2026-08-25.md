---
title: Remote tradingchart engine replica on 192.168.50.232 (VAL-REM-001)
date_modified: 2026-08-25
tags: [mt4-backtest, remote-replica, engine, fidelity, val-rem-001, m2-baselines, oom]
status: active
related: [mission-trading-systems-2026-08-22, mt4-backtest-guide-2026-08-01]
---

# Remote tradingchart engine replica (herbert@192.168.50.232)

**Why:** the local host OOM-kills the tradingchart engine under backtest load (swap 8/8G full;
kernel killed the service twice during M2 validation; WTI 35d chunks peak ~3.6G inside the engine
vs ~3.3Gi available locally). The user sanctioned their second box as a compute surface (2026-08-25).

## What exists now

- **Host**: `herbert@192.168.50.232` — access ONLY via
  `ssh -o BatchMode=yes -o IdentitiesOnly=yes -i ~/.ssh/id_herbert_new herbert@192.168.50.232`
  (alias `herbert-192-168-50-232`). No sudo, no node/git/rsync there by design.
- **Runtime**: `~/node-v22/` (v22.22.0 tarball from local nvm; NOT a system install).
- **Engine copy**: `~/tradingchart/` = local `~/tradingchart` + `pine-live/` (copies of the 5 live
  `.pine` files) + `data/` (canonical M1 CSVs incl. `WTI_GMT+0_NO-DST_M1_merged.csv`) +
  three documented replica-side patches: HOST env bind (`127.0.0.1`),
  `MONGODB_DISABLED=1` startup guard (no mongod remotely), env-only signal-api manifest stub.
  Local engine untouched; patches live only in the shipped copy.
- **Service**: `PORT=3100 HOST=127.0.0.1 NODE_ENV=production MONGODB_DISABLED=1
  CSV_DATA_DIR=$HOME/tradingchart/data SIGNAL_API_MANIFEST_PATH=/tmp/nonexistent-manifest
  NODE_OPTIONS="--max-old-space-size=8192" nohup $HOME/node-v22/bin/node server/index.js`.
  PID in `~/tradingchart/replica.pid`. Bound to remote-localhost ONLY (external probes refused).
- **Fidelity**: VAL-REM-001 **PASS** (2026-08-25) — 4 stored M2 ledger runs re-executed against
  the replica and compared to their `.api.json.gz` artifacts after identical normalization
  (parse JSON, drop top-level `executionTime`, scriptPath prefix rewrite, recursive key sort):
  **zero diffs on all probes**, incl. required WTI c5 (trades_n=6 net=-21.74 PF=0.41) and two H1
  full-year runs (BTCUSD 223 trades, USDINDEX 49 trades). Evidence:
  `trading-dashboard/artifacts/backtests/remote-replica/` (fidelity-report.md,
  sync-manifest.sha256 with 11,287 entries, probe-verdicts.json, normalize.py, probes/,
  bind-evidence/, heavy-run-log.jsonl).

## Gotchas (learned the hard way)

- **V8 heap cap**: Node's default old-space (~2G) OOM-kills WTI 35d chunks even with plenty of
  free system RAM. Always start the replica with `NODE_OPTIONS=--max-old-space-size=8192`.
- **SSH pipe throughput is slow**: ~306MB payload took ~32 min (160KB/s effective). Batch data
  updates separately from code updates; hash-verify both ends.
- **tar layout**: ship a wrapper dir (`tree/`, `data/`) so extraction lands predictably; the
  first payload extracted flat into `$HOME`.
- **Engine reads CSV via `CSV_DATA_DIR`** env (default `/home/herbert/signal-algo-trade`) and
  `.pine` scripts from absolute paths in request bodies — probe bodies must rewrite BOTH the
  scriptPath prefix AND rely on CSV_DATA_DIR pointing at `~/tradingchart/data`.
- **BTCUSD/USDINDEX run at 1h via in-memory resample of M1 CSVs** — their H1 CSV files are NOT
  needed; the M1 sources are (shipped).
- **pgrep -f "node server/index.js" matches your own ssh shell command string too** — filter or
  capture the real node PID at start time.
- **Data freshness contract**: the replica is bit-faithful to the DATA STATE SHIPPED. The nightly
  cron moves local source CSVs forward; re-sync before any assertion-bearing remote run and record
  manifest before/after hashes (VAL-REM-002 requirement). Current merged-WTI hash equals the
  campaign-time hash `63d003e8…`, which is why zero-diff held.

## Using it for M3 MT4 sweeps

VAL-BT-003 explicitly sanctions the replica as executor once VAL-REM-001 passes (it has).
Rules per mission AGENTS.md: one heavy run at a time on the replica; ledger tag `m3cal-` +
executor=remote-replica; response artifacts stored 1:1 under
`artifacts/backtests/calibration/mt4/<SYM>/runs/`; sync-manifest before/after hashes recorded;
sample `free -h` in the campaign log. Local :3000 stays untouched as source of truth.
