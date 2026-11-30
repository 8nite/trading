---
title: MiroFish tilt as real score factor + Jev provider restore
date_modified: 2026-11-07
tags: [fm, mirofish, jev, tilt, signal-blend, shadow, paper-only]
status: active
related: [jev-shadow-provider-2026-11-05, mirofish-fm-live-pilot-2026-09-08]
---

# MiroFish tilt + Jev restore (2026-11-07)

User direction: make MiroFish a real decision factor (was advisory-only +
≤10% paper BUY sizing trim), with Jev usable upstream.

## 1. Jev provider was missing (fixed)

`tests/test_jev.py` imported `JevProvider, call_jev, reset_jev_provider,
validate_jev_questions` from `signals/agents/llm_router.py`, but the
implementation did not exist — the test module failed at collection
(`ImportError`). Restored in `llm_router.py` per
[[jev-shadow-provider-2026-11-05]]: `JEV_ENABLED=0` default no-op,
free (`jev-1.13-free`, zero cost) → paid (`jev-1.13`, $0.042/M in) fallback,
`jev_calls` Mongo logging, strict question validation. 11/11 Jev tests pass;
`test_jev_news_shadow` 6/6 unaffected.

## 2. MiroFish score tilt (new, default OFF)

`signals/mirofish_tilt.py` + `process_candidate` hook (`signals/engine.py`
§4d, legacy path only). Reduce-only: bearish SPY T+1 (`prob_up<0.5` AND
`expected_return_bps<0`) nudges `final_score` down by at most
`FM_MIROFISH_TILT_MAX` (default 0.02); bullish/invalid/stale forecasts read
neutral 0.0. Same strict forecast validity as the sizing pilot (schema, ids,
snapshot hash, `dashboard_delivered`) + next-weekday freshness + paper-mode
gate. Attribution lands on the signal doc as `mirofish_tilt`.

Bounds: never flips HOLD→BUY, never touches sells, never runs calibrated.
Bullish boost / larger bounds still need MIROFISH-FM-PLAN §9 + calibration
review. Enable: `FM_MIROFISH_TILT_ENABLED=1` (paper only). 10/10 new tests
pass (`tests/test_mirofish_tilt.py`); calibration golden suite 34/34 clean.

## 3. CDM: no such provider

No `CDM` match anywhere in the monorepo (code, memory, scripts, models).
Not implemented — need the user to say what CDM is (model id? endpoint?
SystemOne like Jev, or OpenAI-compatible for the gateway?).

## 5. Enabled 2026-11-07 (user direction: MiroFish ON)

`FM_MIROFISH_TILT_ENABLED=1` appended to `algo-trading/.env` (rollback:
set 0). Pipeline was already flowing: 11-06 run `ok`, delivered, t1
prob_up 0.48 / −10bps → Monday 11-09 signal pass reads tilt −0.0008
(reduce-only, verified by pinned-date simulation; Saturday correctly
reads stale/closed). Sizing pilot was already active by code default.
HSI rehearsal cron stays OFF (separate approval + budget). 10/10 tilt
tests pass (weekend-pinned freshness test).

## 6. Builds 2 & 3 (2026-11-07) + issue fixed

- **Repair loop (runner)**: `fm_mirofish_forecast.py` — one bounded correction
  call on validation failure (error list fed back, same immutable
  forecast_id/run_id, `record["repair"]` audit). Shared `_post_synthesis`
  helper; quarantine only if the repair also fails. 2 new tests, 86/86 pass
  in venv. (33 system-python failures are pre-existing missing `alpaca` +
  numpy ABI mismatch — no imports touched.)
- **Gateway honesty**: `translate()` now rejects unknown `response_format`;
  `call_opencode` appends a JSON-only instruction when requested;
  `chat_completions` logs `json_mode` (native/prompt-only/none) per call.
  4 new tests, 27/27 pass.
- **Issue fixed**: tilt freshness test was weekday-fragile (broke on
  Saturdays); pinned to a fixed Friday→Monday pair.

## 4. Dashboard honesty

`/mirofish` stays "ADVISORY ONLY — review requests, never orders": true for
the top layer. The tilt lives in the FM engine (opt-in, default off), so no
page change while the flag is off. When enabled, per-signal `mirofish_tilt`
attribution is queryable on `signals` docs; surface it on the FM page then.

## 7. Safety + provenance repair — 2026-11-26

- User approved real paper decision influence across FM/HSI/Polymarket.
- Fixed the tilt boundary: only a non-calibrated, non-held native BUY/STRONG_BUY
  is eligible. MiroFish may downgrade it to HOLD; it can no longer create or
  strengthen SELL signals or affect holdings/exits.
- Hard cap is 0.02. Freshness uses the authoritative Alpaca NYSE calendar;
  calendar unavailable, wrong session, stale/undelivered/malformed forecast all
  fail neutral. The ≤10% surviving-BUY size reduction remains.
- Workflow funnel rows, decision traces, signals, sizing, and orders carry
  attribution, including BUY→HOLD where no order exists.
- Daily snapshots now include point-in-time FM-universe Mongo headlines with
  publication/first-seen provenance. Thin holiday weeks keep the labelled
  snapshot-derived fallback; no news is invented.
- `FM_MIROFISH_TILT_ENABLED=1` is set in the host FA `.env`. Live evaluation on
  Thanksgiving correctly returns neutral `stale_forecast` (last valid session
  2026-11-13, expected next session 2026-11-16); the next real after-close run
  will re-arm influence for its next NYSE session.
