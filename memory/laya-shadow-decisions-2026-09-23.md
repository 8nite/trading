---
title: Laya shadow for AI-team MT4 decisions
date_modified: 2026-09-23
tags: [ai-team, laya, shadow, decision-jobs]
status: active
related: [INDEX]
---

# Laya shadow for AI-team MT4 decisions (built, not deployed)

Split architecture: code builds deterministic state + enforces block rules,
Laya (`convaiinnovations/laya`, 421M ModernBERT, CPU) scores one `choice`
question per non-blocked symbol, code maps probs to the decision-rules.md
§output schema. LLM keeps narrative-only role in the live deepseek job.

## What exists
- `~/financial-assistance/scripts/ai-team/laya-decide.py` (single file, mt4 only,
  dry-run default; `--post` ingests with `model: laya-shadow`)
- Laya venv: `/tmp/laya-spike/.venv` (uses `--system-site-packages` for torch;
  **promote to a stable path before any cron wiring**)
- Rule gate: mt4.breaker + mt4.stale-bars + mt4.signal-backed (14d published
  counts via signal-api `/api/v1/signals/history`, test sources excluded)
- State per symbol (code-quoted only): 14d count + latest-signal age + open
  position + breaker. SELL top-probability suppressed (long-only). BUY needs
  P >= 0.60 floor, else HOLD.

## Measured (CPU, no GPU on host)
- Cold model load ~150s in-process; warm ~3-5s/question; 4q run = 85s total.
- Directional sanity: drought state -> HOLD, firing state -> BUY (both ckpts).
- `normalize_decision` (emit-brief.py) accepts output unchanged; `model` tag
  flows through, so shadow rows need zero dashboard changes.

## Key finding (2026-09-22 data)
Laya: BUY XAUUSD 0.82 / BTCUSD 0.81 / WTI 0.64 / SPX500 0.64, HOLD USDINDEX
(blocked, 0 signals). Live deepseek job same day: HOLD all (no *active*
signals at scan). Gap cause: 14d counts + recency can't express "firing
NOW", and base-checkpoint probs are over-confident (upstream warns temps
outside [0.5,5] are clamped = uncalibrated). SPX500 BUY on 1 stale signal is
exactly what mt4.signal-backed exists to prevent.

## Update 2026-09-23 (next step done)
- Stable venv: `/home/herbert/.venvs/laya` (system-site-packages torch);
  `laya-decide.py` uses `$LAYA_PY` (defaults there). Scratch `/tmp` is wiped
  between runs — nothing load-bearing may live there.
- 48h-active gate added (`signals/history`: `signal_time`<=48h, test sources
  excluded): SPX500 stale-BUY eliminated, USDINDEX blocked; WTI/XAU/BTC scored
  (3q in 31s). Plus `mt4.ack-discipline` warn rule (unacked EXPIRED >2h) and
  `ack-gap` risk flags from the same fetch — one API call, no extra latency.
- Wrapper: `laya-decision.sh` (precheck + file-only decide + lock/log, cron-style).
  Verified exit 0. **Not in crontab.**
- CLOBBER GUARD: dashboard `saveDecision()` upserts by `{system}|{date}`, so
  `--post` is now a hard refusal in code. Shadow stays file-only until ingest
  carries a model-suffixed id (dashboard change, proposed not built).
- Agreement vs live (different days, indicative only): 2/5. Live 09-22 HOLD-all
  vs shadow 09-23 BUY XAU/BTC/WTI — but 09-23 has a fresh CONSUMED WTI signal
  (10:13Z, order placed), so today's BUY-lean is arguably correct. Same-day
  comparison is the real test going forward.

## Verification 2026-09-23 (~07:45 ET, all pass)
- py_compile (laya-decide, laya-refit) + bash -n (wrapper) OK; cron line 195
  present; stable venv imports laya.
- Fresh dry-run: exit 0; strict assertions passed (5 symbols in order, BUY>=0.60
  floor, no SELL surfaces, confidences in [0,1], rules detail<=200, memory file
  written) + `normalize_decision` accepts unchanged.
- `--post` exits 1 with refusal; live `decision-mt4.json` untouched (still
  2026-09-22 deepseek HOLD).
- Refit recomputed from saved 70 samples: NLL(1)=1.3512 NLL*=1.0994~=ln3,
  ECE(1)=0.5532 ECE*=0.4968, T*=5.0 — matches report (tolerance 1e-3; first
  attempt used 1e-9 vs rounded stored values, corrected).
- Wrapper full run: exit 0, 29s (precheck + 3q scoring), shadow row written.
  (One wrinkle: scoring latency varies run to run — 29s to 85s observed.)

## Temperature refit — done, NOT applied (2026-09-23)
`laya-refit.py`: 70 backfilled pairs (15 weekdays x 5 symbols; states rebuilt
from timestamped signals/history as of 10:15 ET, labels from forward 24h H1
returns, +-0.25% deadband). Full report: `.ai-team/laya-refit.json`.
- Laya top-1: BUY 57/70 (81%) vs true BUY 25 / HOLD 25 / SELL 20. Systematic
  BUY bias ("N active signals" reads bullish; SELL predicted 0/70).
- T* = 5.0 = grid edge, NLL 1.35 -> 1.10 (= uniform ln3). ECE still 0.50.
  Verdict: scores carry ~no forward-return signal; best fit = flatten.
- Decision: LAYA_TEMP stays 1.0. Flattening would turn Laya into an
  expensive HOLD-generator and destroy the experiment's information value.
  Gates + floors remain the real safety; probs are informational only.
- Revisit after live shadow pairs accumulate, with outcome = live-job
   agreement + realized attribution — not forward returns (mandate is
   echo-flow, not alpha).

## Still open
- Cron installed 2026-09-23 (line 195, `40 10 * * 1-5`); rollback:
  `crontab -l | grep -v laya-decision | crontab -`.
- Dashboard model-suffixed decision id if shadow rows should be visible in
  /ai-team instead of file-only.
