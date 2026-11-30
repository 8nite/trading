---
date_modified: 2026-06-15
tags: [hsi, options, fixes, cron, timezone, model-quality, dte-urgency, intermarket-fallback]
projects: [financial-assistance]
related:
  - [[hsi-options-fixes-2026-06-11]]
  - [[hsi-build-session-2026-06-06]]
  - [[hsi-time-window-gate-2026-06-06]]
  - [[hsi-multi-signal-decision-2026-06-06]]
---

# HSI Options System — Bug Fixes Round 2 (2026-06-15)

## Context

Audit session triggered by a "yesterday" check on the HSI options system. Sunday
(2026-06-14) was correctly skipped (HK market closed). But three days of HSI
cron activity had gone silent, two of the four prediction horizons were
persistently broken, and the open CALL position was drifting toward expiry
with no scheduled close plan.

This session: 5 fixes shipped, all 11 DTE-urgency unit tests pass, all 4
intermarket fallback tests pass, model fit now skips structurally-unusable
horizons on subsequent runs.

---

## Fix #1 — Log path mismatch (monitor + PnL)

**Symptom**: `hsi-monitor-cron.log` and `hsi-pnl-cron.log` were 0 bytes;
`hsi-monitor.log` and `hsi-pnl.log` had only old entries. Looked like monitor
+ PnL had stopped running entirely.

**Root cause**: crontab redirected to `*-cron.log` files; the shell scripts
internally wrote to the un-suffixed `*.log` files. Two paths, one written, one
empty. Cron-level stdout/stderr (timeouts, signal kills) silently dropped.

**Fix**: aligned crontab redirects with the scripts' internal `$LOG` variable.
Removed the empty `*-cron.log` files. Added a comment in each script marking
the path as the canonical write target so future edits stay in sync.

Files: `hsi/scripts/hsi-monitor-cron.sh`, `hsi/scripts/hsi-pnl-cron.sh`,
user crontab.

---

## Fix #2 — Cron schedule was 12h off (HKT vs EDT)

**Symptom**: `hsi-cron.log` last entry was 2026-06-09 03:00:12 HKT. Manual
`--force` runs were keeping the system alive but no scheduled cron was firing
during HKT 09:00-15:30. The other cron jobs (gws, k3s, market-analysis) were
firing normally — so the daemon was fine, the HSI schedule was wrong.

**Root cause**: Vixie cron (Ubuntu default) **ignores `TZ=` in user crontabs**.
The schedule was `TZ=Asia/Hong_Kong */15 9-15 * * 1-5 ...` which cron
interpreted in the system TZ (EDT, -04:00). So the cron fired during EDT
9-15, which is HKT 21-03 — the absolute wrong window. The `time_window.py`
gate then refused all of those (AHT block) but the runs still happened and
counted as "system working".

**Evidence in logs**:
- 2026-06-06 10:21 EDT (= 22:21 HKT) — fired, blocked
- 2026-06-08 21:35 HKT (= 09:35 EDT) — fired, blocked (lunch in HKT)
- 2026-06-09 03:00 HKT (= 15:00 EDT) — last scheduled fire, then silence

**Fix**: rewrote the three HSI crontab lines to use EDT-converted hours
(`*/15 21-23 * * 0-4` + `*/15 0-3 * * 1-5` for the signal/monitor, `30 3 * * 1-5`
for PnL). Cron reloaded at 16:27 EDT. First scheduled HKT-09:35 fire is
Tue 2026-06-16 21:35 EDT.

The day-of-week `0-4` (Sun-Thu) on the 21-23 EDT range covers the morning
cross-over (HKT 09:00-11:45 = EDT 21:00-23:45 of the previous day). The `1-5`
on the 0-3 range covers daytime HKT. The `time_window.py` module still
enforces HKT 9-15 internally as a defense-in-depth — if cron is re-tuned
wrong again, the gate refuses anyway.

**Lesson**: Vixie cron does NOT honor `TZ=` in user crontabs. Convert times
to system TZ at scheduling time, or use `/etc/cron.d/` files (which do
honor `TZ=`). Verified with `man 5 crontab` and by reading
`/usr/sbin/cron --help` flags.

Files: user crontab (lines for `hsi-cron.sh`, `hsi-monitor-cron.sh`,
`hsi-pnl-cron.sh`).

---

## Fix #3 — 14d/28d model training waste

**Symptom**: 14d model produced AUC=0.125 (worse than random) on every retrain.
28d model had val_pos_ratio=0.0 (single-class val set). Both were marked
unusable but the system still retrained them every run (wasting compute) and
saved the unusable `None` model to disk (cluttering the model dir).

**Root cause**: with 246 daily HSI rows and 4 horizons, the val set at
val_frac=0.2 ends up at n=38 for all horizons. At that size, AUC is noise
— a single flipped label swings AUC from 0.9 to 0.1. 7d (val_n=38) has
historically held AUC ~0.7, so it's borderline-OK; 14d/28d are structurally
underpowered with this data.

**Investigation**: built a quick diagnostic (`/tmp/opencode/diagnose14d.py`).
Naive baselines on the val set:
- `ret_5d > 0` → AUC 0.667
- `rsi_14 > 50` → AUC 0.733

So there IS signal in the features for 14d prediction. The 0.125 AUC is the
model learning the *wrong* direction, likely overfit on the val set's small
n. Not a feature bug; a data-sufficiency bug.

**Fix** (3 changes in `src/hsi/model.py`):

1. **Pre-flight check in `fit()`**: refuse to train if `val_n < 30` OR
   `< 5` samples per class. Skip the entire `HistGradientBoosting` fit and
   mark unusable with reason `insufficient val data`.

2. **Save logic in `fit_or_load()`**: only `m.save()` if `m.model is not
   None`. If the prior on-disk model was also unusable, remove the stale
   file. If the prior was usable, keep it (don't downgrade a working model
   on a single bad retrain).

3. **Skip retrain on known-unusable horizons**: read the aggregate
   `hsi_model.metrics.json` at startup. If a horizon is in there as
   `usable: false`, skip the fit entirely. The data hasn't changed shape
   between runs, so a structurally-broken horizon will never become viable
   by retraining.

**Result**: model dir now contains only `hsi_model_3d.joblib` and
`hsi_model_7d.joblib`. Each cron run trains 2 models instead of 4. 14d/28d
are flagged `model_skip_known_unusable` and `predict_for_dte` interpolates
between 3d and 7d (with the existing decay logic).

Files: `hsi/src/hsi/model.py`. Removed stale `hsi_model_14d.joblib` and
`hsi_model_28d.joblib`.

---

## Fix #4 — DTE-urgency close rule

**Symptom**: open position `HK.HSI260629C24800000` (CALL, entry 238.0 HKD)
drifted from -19.8% (DTE 19) to -24.8% (DTE 18) to -23.9% (DTE 18) with
no scheduled action. P&L was well within the [-30%, +80%] stop/take band
for the DTE≤14 bucket, so the monitor kept reporting HOLD. DTE was
decreasing daily; if HSI doesn't move, theta decay will mechanically push
the position to -30% by expiry.

**Root cause**: the existing stop/take/trail logic is fine for normal
up-and-down price action, but ignores the **theta acceleration** that
happens in the last week of an option's life. A position in HOLD band at
DTE 5 will likely *not* be in HOLD band at DTE 0 — it will be in stop
territory, but the stop fires at the bid and we get the worst of both
worlds (theta decay + low bid).

**Fix**: added `CLOSE_DTE_URGENCY` action in `position_monitor.py`. Fires
when:
- DTE ≤ `dte_max` (default 7)
- P&L ≥ `pnl_floor` (default -0.15)
- P&L < `take_profit_pct / 2` (don't force-close winners)

Logic: in the last 7 days of life, if we're not bleeding more than -15%
already, exit at the bid voluntarily. We sacrifice 0-15% to skip the
last-week-of-life theta decay. Configurable in `settings.yaml` under
`strategy.dte_urgency`.

**Tests**: 11 unit-test cases pass (`/tmp/opencode/test_urgency.py`).
Covers the boundary conditions: DTE at the edge, P&L at the floor, P&L
in profit/loser/trail territory, missing DTE, missing cfg, expiry day.

Files: `hsi/src/hsi/position_monitor.py`, `hsi/config/settings.yaml`.

---

## Fix #5 — USD/CNH resilience in intermarket.py

**Symptom**: yfinance returned empty for `CNH=X` on 2026-06-10 and 2026-06-11
(`yf_empty` warning). The intermarket module silently used `usdcnh_chg=0.0`
and the system carried on, masking a potentially-bearish CNH signal.

**Root cause**: yfinance periodically stops serving `CNH=X` (offshore yuan)
and serves `CNY=X` (onshore yuan) instead. The two are tightly correlated
but the symbols are not interchangeable. The old code had no fallback.

**Fix** (3 layers of resilience in `src/hsi/intermarket.py`):

1. **Ticker fallback chain**: try `CNH=X` → `CNY=X` → `USDCNY=X` in order,
   return first non-empty.

2. **Disk cache** at `data/state/intermarket_cache.json`. Written at end of
   every `analyze()` call with `ts` and the three 5d changes. Read by
   `_cached_usdcnh_chg()` when all yfinance calls fail.

3. **Cache age limit** of 7 days. Beyond that, return 0.0 (neutral) and log
   `intermarket_usdcnh_cache_too_old`. Better to be neutral than anchor a
   decision on week-old macro data.

When the cache is used, the confidence contribution from usdcnh is halved
and an `intermarket_usdcnh_cache_fallback` log line is emitted with the
age in days.

**Tests**: 4 cases pass (`/tmp/opencode/test_intermarket.py` +
`/tmp/opencode/test_analyze.py`):
- CNH=X fails, CNY=X succeeds
- All yfinance fail, cache (1d old) returns 0.008
- Cache 10d old returns 0.0 with warning
- No cache file returns 0.0

Files: `hsi/src/hsi/intermarket.py`.

---

## What still needs attention

1. **Open CALL position** (HK.HSI260629C24800000). Now DTE ~11 (expiry
   2026-06-29). With Fix #4 in place, when DTE drops to 7 the monitor will
   auto-close IF P&L is ≥ -15%. Currently -23.9% so it would not auto-close
   (below pnl_floor); the -30% mechanical stop will fire. Manual review
   before Friday 2026-06-20 (DTE 9) is recommended.

2. **Fetch_data apparent bug**: separate from the cron issue. The
   `hsi_history.parquet` last refresh was 2026-06-08 even when cron was
   firing (the cron fires ran but maybe the hsi_history_saved log line is
   not present in every cycle — see log line 30: fetch started but no
   `hsi_history_saved` event). Worth checking separately if the parquet
   isn't being written on every fetch.

3. **Yahoo rate limits**: the new fallback chain makes 3 yfinance calls per
   cycle. If yfinance rate-limits us, all 3 fail and we fall back to cache.
   Watch for `intermarket_usdcnh_all_failed` in logs.

4. **Model cadence**: 14d/28d are now permanently unusable until we have
   ~500+ daily HSI rows (mid-2027 at current data growth rate). Until then,
   the system relies on 3d/7d models with DTE-aligned interpolation. Re-evaluate
   the 14d AUC in 3 months.

---

## Files changed

- `hsi/scripts/hsi-monitor-cron.sh` (comment + log path)
- `hsi/scripts/hsi-pnl-cron.sh` (comment + log path)
- `hsi/src/hsi/model.py` (pre-flight check, save logic, known-unusable skip)
- `hsi/src/hsi/position_monitor.py` (`_dte_urgency_hit`, `CLOSE_DTE_URGENCY` action)
- `hsi/src/hsi/intermarket.py` (fallback chain, disk cache, age limit)
- `hsi/config/settings.yaml` (dte_urgency config block)
- user crontab (3 lines rewritten for EDT-converted HKT hours)
- `hsi/data/models/hsi_model_14d.joblib` removed
- `hsi/data/models/hsi_model_28d.joblib` removed
- `hsi/logs/hsi-monitor-cron.log` removed (was empty)
- `hsi/logs/hsi-pnl-cron.log` removed (was empty)

## Test artifacts (in /tmp/opencode, ephemeral)

- `diagnose14d.py` — class balance + naive baseline AUC for 14d target
- `test_fit.py` — retrain smoke test for HSIMultiModel
- `test_predict.py` — predict_for_dte smoke test
- `test_urgency.py` — 11 DTE-urgency unit tests (all pass)
- `test_intermarket.py` — 4 intermarket fallback tests (all pass)
- `test_analyze.py` — full analyze() with mocked yfinance
- `fix_cron.py` — Python script that generated the corrected crontab

These are not committed; re-run from notes if needed.
