---
title: HSI MiroFish gate (shadow) + news actionability fix
date_modified: 2026-11-14
tags: [hsi, mirofish, news, decision-blend, sizing-gate, shadow]
status: active
related: [hsi-futures-econ-news-upgrade-2026-08-21, hsi-event-gating-upgrade, sleeve-registry]
---

# HSI MiroFish gate (shadow) + news actionability fix — 2026-11-14

## What changed

1. **News actionability gate** (`scripts/run_signal.py`): `NewsFetcher` sentiment
   is now passed to `decide()` only when `is_actionable()` (>=3 HSI-relevant
   articles). Thin/noise days pass `news_sentiment=None` so the engine
   redistributes the 0.08 weight instead of blending noise. `news_sig` is kept
   for the Telegram report either way.
2. **MiroFish rehearsal gate, shadow mode** (new `src/hsi/mirofish_gate.py`,
   wired in `run_signal.py` between `decide()` and `journal_decision()`):
   reads the latest nightly verdict from `~/.mirofish/runs.jsonl` and maps it
   to a size factor only — `risk_off` (panic >= 0.6 or sentiment <= -0.4) x0.5,
   `high` volatility x0.7, calm/stale 1.0. Never flips direction, never blocks
   (same class as econ HIGH-event sizing). `config/settings.yaml`:
   `mirofish_gate.enabled: false` — shadow until walk-forward Brier evidence
   clears the promotion bar. Stale verdicts (>20h) ignored; `--force` bypasses.
3. **Tests**: `tests/test_mirofish_gate.py` — 9 pass (disabled/missing/stale/
   panic/sentiment/high-vol/calm/latest-wins/min-confidence).

## Verification

- New tests 9/9 pass. Full suite: 68 pass, 1 fail —
  `test_val_hsi_003_pessimistic_slippage_sweep` fails identically on pristine
  `settings.yaml` (additive-only diff, +16/-0), so pre-existing and
  data-window-dependent (live sliding-window replay), unrelated to this change.

## Promotion path (not done)

Enable (`enabled: true`) only after: walk-forward Brier of rehearsal verdicts
vs baseline over >=20 resolved sessions + heartbeat-age surfacing on the
dashboard HSI card (FM-card pattern). Mirror the FM ≤10%-sizing discipline —
current 0.5/0.7 factors are placeholders pending that calibration.

## Paper decision gate enabled — 2026-11-26

User approved MiroFish as a real decision input for all paper systems. The
producer now emits `hsi-mirofish-rehearsal/v1` with run/session/target-session,
seed hash/bytes/staleness, simulation completion, and delivery provenance.
Only complete, non-synthetic, fresh-seed, dashboard-delivered runs are
decision-grade.

The consumer is enabled for `SIMULATE`/`PAPER` only and requires the current
HKEX target session. Risk-off/high-vol verdicts shrink larger sleeves; when the
whole-contract result is zero (including the current `max_qty: 1` sleeve and
s5 explore), the entry is blocked as `MIROFISH_BLOCK` without changing the
native direction. `--force` bypass is attributed; exits never read the gate.
Malformed, stale, partial, dry-run, wrong-session, or REAL-mode input is neutral.

Live verification 2026-11-26: `sim_49d1e6be285b` completed 6 rounds and produced
panic 0.75 / sentiment −0.40 / high volatility. The consumer returned applied
factor 0.50 for target session 2026-11-27; canonical dashboard re-push and the
risk review hook succeeded.
