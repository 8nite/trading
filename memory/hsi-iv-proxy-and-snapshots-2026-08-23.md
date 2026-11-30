---
title: HSI IV Proxy & Models Snapshot (M1)
date_modified: 2026-08-23
tags: [hsi, iv-proxy, parkinson, garman-klass, realized-volatility, calibration, sim-replay, backtest-safety, mission-m1]
status: active
related: [mission-m1-data-foundations-2026-08-23, wti-m1-backfill-2026-08-23, hsi-futures-econ-news-upgrade-2026-08-21]
---

# HSI IV proxy + models safety snapshot — 2026-08-23

Mission M1 feature `m1-iv-proxy-and-snapshots`. Report with full reproduction commands:
`artifacts/backtests/m1-report.md` §I1–I8. Artifacts:
`artifacts/backtests/m1-iv-proxy-and-snapshots/`.

## What exists now

- **`~/financial-assistance/hsi/scripts/build_iv_proxy.py`** — builder. Parkinson +
  Garman-Klass blend (equal weights on daily-variance scale), annualized sqrt(252),
  trailing window **10 trading sessions** (NOT the architecture's 21d default — see
  gotcha below). OLS affine calibration `IV = 0.76567·RV + 0.12435` vs daily-mean real
  chain IV on the overlap 2026-05-12..2026-08-21 → **n=54, r=0.6085, p=1.1e-6**
  (threshold 0.6 met un-relaxed). Emits NEW file; never writes iv_history.jsonl.
- **`hsi/data/processed/iv_proxy_history.jsonl`** — 2480 rows, 2016-07-22..2026-08-21.
  Schema per line: `{"date": "YYYY-MM-DD", "iv": float, "rv_ann": float,
  "source": "calibrated_overlap"|"projected"}`. Plausible band checked [0.05, 1.20];
  observed 17–48 vol pts.
- **`hsi/tests/test_iv_proxy.py`** — 11 offline tests (closed-form estimator checks,
  OLS recovery, contract, recompute-from-parquet).
- **sim_replay.py `--iv-series PATH`** — flag-gated external IV series (accepts `ts` or
  `date` keys; relative paths resolve from the hsi root). Default `""` = legacy behavior,
  proven byte-identical by pre/post-patch control runs (md5 match, seed-42 determinism).
- **Models snapshot**: `artifacts/backtests/m1-iv-proxy-and-snapshots/
  hsi-models-snapshot-20260823T211250Z.tar.gz` + `models-snapshot-manifest.sha256`
  (6/6 members restorable, hashes = preservation record). Created BEFORE any mission
  `full_backtest` invocation — it is the restore point for the FIRST such run.

## Gotchas (do not rediscover)

- **21d RV window cannot hit r≥0.6 vs real IV here** — correlation decays MONOTONICALLY
  with trailing-window length on the overlap (r≈+0.61 @10 sessions → +0.25 @21 → negative
  @30+). Real chain IV moves too fast for a 21-session mean. Full sweep table:
  `window-sweep.json` artifact. If recalibrating later, keep PV+GK family, sweep window.
- **Classic GK daily variance goes NEGATIVE on quiet sessions** (0.5·mean(ln(H/L)^2)
  −(2ln2−1)·mean(ln(C/O)^2)); clip at zero is required and present. Don't "fix" GK to a
  different constant — 8/ln2 scaling was an early bug that halves the range term.
- **Real IV has 66 dates but only 54 join** to HSI sessions (12 HKG Sat/Sun/holiday dates);
  join is exact-calendar-date, deliberately no as-of fudging.
- **`iv_history.jsonl` overlay in sim_replay uses MAX per day** (not mean) in the legacy
  path; the proxy file has one row/day so `--iv-series` bypasses that quirk cleanly.
- **models snapshot rule**: any future `full_backtest.py` run must happen AFTER checking
  the archive exists and restoring after unless explicitly retraining. Current live models
  still hash-match the manifest (only metrics.json mtime moved, bytes identical).
- **`iv_history.jsonl` is APPEND-ONLY BY THE LIVE RUNNER**: every `run_signal.py` run (even
  `--no-telegram`) appends the current chain-IV sample. The M1 preservation hash covers only
  the pre-mission prefix — verify with `head -c 51935 <file> | sha256sum` (= ecd1b75c…),
  NOT whole-file equality; the file legitimately grows by ~1 row per live signal run.
- Pre-existing test failure (not ours): `test_val_hsi_005_flags_off_v07x_regression`
  expects combine mode `weighted`, user's live settings.yaml says `relative`. 37/38 pass.

## Commands

```bash
cd ~/financial-assistance/hsi
uv run python scripts/build_iv_proxy.py --report-out <report.json>   # exit 0 ⇔ r≥0.6
uv run pytest tests/test_iv_proxy.py -q                              # 11 passed
uv run python scripts/sim_replay.py --period 93 --json --iv-series data/processed/iv_proxy_history.jsonl
uv run python scripts/sim_replay.py --period 365 --json --iv-series data/processed/iv_proxy_history.jsonl
```

Commits: financial-assistance `51a78b4` (builder+flag+tests), trading-dashboard `8b6caff`
(report section + artifacts incl. snapshot tar).
