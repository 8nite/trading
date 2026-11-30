---
title: M4 final cross-system report and evidence package
date_modified: 2026-08-27
tags: [m4, final-report, promotion, calibration, mt4, hsi, fund-manager, safety-snapshot, liveness, evidence-hygiene]
status: active
related: [m3-ranking-recommendations-2026-08-26, m4-mt4-promotions-2026-08-27, hsi-m4-promotion-2026-08-27, fm-m4-promotion-2026-08-27, mission-trading-systems-2026-08-22]
---

# M4 final cross-system outcome — 2026-08-27

## Outcome

The final M4 package is
`artifacts/backtests/calibration/final-report.md` plus
`final-report.json`. FM `chan-mingain005` was the only promotion. The
debate-on replay matched the M3 fast sweep at net `$24,275.85`, PF `2.247`,
42 trades, and `36.12%` return, with 295 successful opencode calls in
scratch DB `mission_m4fm_chan_mingain005_debate`. Its four flags were appended
to `/home/herbert/financial-assistance/algo-trading/.env`.

MT4 did not promote any symbol. BTCUSD session `0700-1700` failed M4 G1/G2
(`n=4/PF=0.57/net=-1,188.26`; `n=8/PF=0.61/net=-2,646.38`), and USDINDEX
failed early gates plus the RR=1.0 stable neighbor (`PF=0.70`). XAUUSD,
SPX500, and WTI did not clear the M3 ranking floor (`PF/n=0.4883/58`,
`0.6120/111`, and `1.2208/10` respectively).

HSI did not promote S1, S2, or S4. S1 and S2 best PFs were `0.305599` and
`0.330767`; S4's further-OTM two-leg candidate passed seed PF checks
(`11.249501/8.363745/9.522514`) but had only `7/7/8` trades and cannot be
represented by the live single-option selector.

## Safety and liveness

`calibration/safety-snapshots/post/` contains all seven required element
groups. `calibration/live-surface-diff-bijection.{md,json}` proves that the
only real-surface delta is the one appended FM block; ConfigMap/Pine/HSI
settings/cron/model hashes are unchanged. The default FM DB sentinels remain
`753/753/753`, `orders=1400`, `signals=1805`; non-sentinel
`llm_calls`/`risk_snapshots` drift is documented as natural runtime activity.

The final liveness artifact is `calibration/final-liveness-gate.txt`:
signal-api returned `status=ok`, risk gate `ACTIVE`, all five bars fresh and
EA v3.11 healthy; HSI `run_signal.py --no-telegram` exited `0`; the
redaction-safe FM flag parser returned `FM_ENV_CHECK=PASS`; and dashboard
`/api/health` returned `overall=ok` with all six sources healthy. The next-day
FM cron verification is handed off for 2026-08-28 at 13:00 EDT because the
mission closed before that scheduled run.

## Durable evidence and recommendations

The complete source ledger is copied to
`artifacts/backtests/calibration/backtest-ledger.csv` with SHA-256 sidecar
`backtest-ledger.csv.sha256`. The evidence-hygiene sweep is
`calibration/evidence-hygiene.{md,json}`; the historical HSI import-fail
sentence was reworded because its standalone raw log was not retained, and no
phantom artifact is claimed.

Forward work: obtain longer consistent-basis WTI history to lift samples above
`n≥24`; filter XAUUSD corrupt bars upstream; add a local tradingchart
`MemoryHigh` guard or favor the sanctioned replica for engine-heavy work;
collect real HSI IV and implement faithful two-leg paper execution; and wait
for at least 200 FM labels before rank-IC recalibration (only 18 are
available).
