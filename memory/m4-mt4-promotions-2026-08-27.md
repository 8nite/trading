---
title: M4 MT4 promotion verdict — no promotion
date_modified: 2026-08-27
tags: [m4, promotion, mt4, backtest, calibration, no-promotion, remote-replica]
status: active
related: [m3-mt4-calibration-sweeps-2026-08-26, m3-ranking-recommendations-2026-08-26, mt4-backtest-guide-2026-08-01]
---

# M4 MT4 promotion verdict

The M4 MT4 campaign completed on 2026-08-27 using the sanctioned
`herbert@192.168.50.232` replica, remote-localhost `127.0.0.1:3100`. It ran
24 serialized HTTP 200 backtests with before/after verification of the
11,295-entry sync manifest.

## Outcome

- **BTCUSD session 0700–1700 ET** (`m3cal-btcusd-017-full`): G1/G2 failed
  (G1 n=4, PF=0.57, net=-1,188.26; G2 n=8, PF=0.61, net=-2,646.38).
  G3/G4, shifted replication, and both one-hour session neighbors passed, but
  the SOP is fail-fast, so no promotion.
- **USDINDEX live defaults** (`m3cal-usdindex-001`): G1/G2/G3 failed on
  sample size or profitability. G4 passed, but the stable-region set also
  failed at the RR=1.0 neighbor (PF=0.70), so no promotion.
- **XAUUSD, SPX500, WTI**: no M3 ranked row met the n≥24/PF≥1.0 floor.
  Best rows were respectively PF=0.4883/n=58, PF=0.6120/n=111, and
  PF=1.2208/n=10.

The complete record and machine-readable chain are
`artifacts/backtests/calibration/verdicts/mt4-no-promotion.md` and
`mt4-no-promotion.json`. Requests, compressed API responses, summaries, and
ledger rows are under `artifacts/backtests/calibration/mt4/`; the exact
campaign driver is `run-m4-promotion.py`.

No `.pine` file, release archive, ConfigMap, workload, or trading account was
changed. The live ConfigMap resourceVersion remained `23655685`, and no
rollback is applicable.
