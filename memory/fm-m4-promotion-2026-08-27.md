---
title: FM M4 promotion — debate-confirmed chan-mingain005
date_modified: 2026-08-27
tags: [fund-manager, fm, m4, promotion, calibration, debate, safety-snapshot, rollback]
status: active
related: [fm-m3-calibration-sweeps-2026-08-27, m3-ranking-recommendations-2026-08-26, mission-trading-systems-2026-08-22]
---

# FM M4 promotion — 2026-08-27

## Outcome

The binding FM branch trigger found eligible rows in
`artifacts/backtests/calibration/fm/ranked.json`, so the top eligible row
`chan-mingain005` was required to receive a debate-on replay. The re-run
confirmed the recommendation, and the four winner flags were appended to
`/home/herbert/financial-assistance/algo-trading/.env`:

```text
TECH_MOMENTUM_V2=1
EXIT_CHANDELIER=1
CHAN_ATR_MULT=4.0
CHAN_MIN_GAIN=0.05
```

The complete claim-bearing record is
`artifacts/backtests/calibration/promotions/fm-chan-mingain005.md`.

## Debate evidence

- Window: `2025-07-01..2026-06-30`, 251 trading days.
- Scratch DB: `mission_m4fm_chan_mingain005_debate`; seed cache:
  `mission_fm_baseline`.
- Provider: opencode at `http://127.0.0.1:3030`,
  `opencode-go/deepseek-v4-flash`, variant `max`.
- `BACKTEST_SKIP_DEBATE` was explicitly unset.
- 295 total and 295 successful `llm_calls`, all provider `opencode`; 281
  signals carried debate payloads.
- Fast sweep and debate-on replay both returned PF `2.247`, net realized
  `$24,275.85`, return `36.12%`, and 42 closed trades.
- Replay JSON:
  `artifacts/backtests/calibration/fm/m4-fm-debate.json`; full log:
  `artifacts/backtests/calibration/fm/logs/m4-fm-debate-20260827T123000Z.log`.

## Live safety and verification

The `.env` change preserved the 8,476-byte pre-existing prefix
(SHA-256 `86fa0512d8a3dc73f56cadf4dae521fa33d986fbc573d59707ab2da1058cf011`)
and appended 588 bytes only. Redacted diff and append proof are
`artifacts/backtests/calibration/fm/m4-fm-env-diff-redacted.txt` and
`m4-fm-env-append-check.txt`. The appended block contains a commented
rollback instruction that removes only that block and restores the prior
`CHAN_MIN_GAIN=0.10` value.

The post safety snapshot under
`artifacts/backtests/calibration/safety-snapshots/post/` contains all seven
required groups. ConfigMap, Pine hashes, HSI settings, cron, and HSI models
are unchanged. Protected FM sentinel counts remain
`bt_daylog/bt_checkpoint/bt_equity_curve=753/753/753`, `orders=1400`, and
`signals=1805`. Non-sentinel live count movement
(`llm_calls` 2→3 and `risk_snapshots` 242→241) is documented as external
smoke-call/TTL activity in
`artifacts/backtests/calibration/safety-snapshots/fm-db-counts-reconciliation.md`.

Mission closure precedes the next live run. Verification is handed off for
Friday 2026-08-28 at 13:00 EDT, using the existing
`/home/herbert/financial-assistance/scripts/ai-team/fm-brief.sh main` cron
entry. Check:

```bash
grep -E 'FM main AI end 2026-08-28 .* phase_rc=0 agent_rc=0 emit_rc=0 ===' \
  /home/herbert/financial-assistance/logs/ai-team-fm-main.log
```

Review the corresponding timestamp in
`/home/herbert/financial-assistance/logs/ai-team-cron.log`; the phase output
is `/home/herbert/financial-assistance/logs/main-phase.log`.
