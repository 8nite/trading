---
title: Test env-isolation repair (phase2 flags, import smoke, scratch child, TESTCAL)
date_modified: 2026-11-26
tags: [lesson, test-hygiene, env-isolation, fund-manager]
status: active
related: ["[[2026-11-24-test-fixture-journal-leak]]"]
---

# Test env-isolation repair (2026-11-26, full suite 946 passed / 0 failed)

## Symptom

Full suite had 8 failures, all env-dependent (green in CI without `.env`):
5x `test_phase2_flags.py`, 2x `test_core_engine_safety_closure_acceptance.py`
(import smoke + scratch VAL-005), 1x flaky `test_concurrent_initial_persists`
(passed in isolation).

## Root causes

1. `load_dotenv(override=True)` (intentional 2026-10-13 prod precedence fix)
   clobbers test-pinned env on `importlib.reload`. Test comment claiming
   "load_dotenv never overrides an already-set var" was wrong with
   `override=True`.
2. `calc_position_size` tests assumed `macro_mult=1.0`, but live `.env`
   (FRED key + remote Mongo) yields a real macro adjustment (~0.6).
3. Hardcoded `/home/herbert/financial-assistance/...` paths stale after
   monorepo move; smoke test read the wrong `.env`.
4. `_env_mongo_endpoints` naive parse kept `.env` quotes
   (`MONGO_URI="mongodb://..."`) → URI parse fail → localhost fallback →
   permitted/blocked mismatch.
5. Scratch child: mission import's `load_dotenv(override=True)` restored
   prod `MONGO_DB=algo_trading` over the parent-supplied scratch DB →
   guard correctly failed closed (`non-scratch database`).
6. `trace_line` (logs/decision-traces.jsonl) unstubbed in
   `test_milestone3_fixes.py` → every pytest run appended TESTCAL rows
   (445 purged, backup `logs/decision-traces.jsonl.bak`).

## Fix (test-only, zero prod behavior change)

- `tests/test_phase2_flags.py`: reload window forces `override=False`
  (live `.env` supplies non-pinned vars like `RISK_PER_TRADE`, pins win);
  position-size tests stub `signals.macro.get_macro_risk_adjustment → 1.0`.
- `tests/test_core_engine_safety_closure_acceptance.py`: `_REPO_ROOT` /
  `sys.executable` replace hardcoded paths; quote-strip `.env` parses;
  backtest smoke skips when repo absent; scratch child re-asserts
  `MONGO_URI/MONGO_DB` from cfg after mission imports.
- `tests/test_milestone3_fixes.py`: also stub `signals.social.trace_line`.
- Purged 445 TESTCAL rows from `logs/decision-traces.jsonl`.

## Rule

Any test reaching real `process_candidate` must stub BOTH
`append_pending_entry` AND `trace_line`, or set
`engine.FM_DECISION_JOURNAL=False`. Any test reloading a
`load_dotenv(override=True)` module must force `override=False` in the
reload window (never change prod to `override=False` — breaks the
2026-10-13 cron-wrapper precedence fix). Never hardcode checkout paths;
derive from `Path(__file__)`.
