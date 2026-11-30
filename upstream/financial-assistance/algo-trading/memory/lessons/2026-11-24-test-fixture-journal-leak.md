---
title: Test fixture leak into live decision journal
date_modified: 2026-11-24
tags: [lesson, test-hygiene, decision-journal, fixtures]
status: active
related: ["[[decision-journal-2026-08-21]]"]
---

# Tests wrote 423 TESTCAL rows into the live journal (fixed 2026-11-24)

## Symptom

`output/fm_decision_journal.jsonl` held 506 lines, 423 of them `TESTCAL` /
`run_id=test-run` / `signal_id=mock_id_1` / `entry_price=100.0` — all resolved
with `skip_code=INSUFFICIENT_PRICE_DATA` (fake ticker has no price history).
Only 83 lines were real decisions. Label counts and any journal query were
drowned in fixture noise.

## Root cause

`signals/engine.py:FM_DECISION_JOURNAL` is read from the live `.env` (currently
`on`), and `process_candidate` calls the real `append_pending_entry` against
the module-level `JOURNAL_JSONL` prod path. `tests/test_milestone3_fixes.py`
(Fix #1 test) calls real `process_candidate` with mocked Mongo but an
unstubbed journal write — every plain `pytest` run appended more TESTCAL rows.
`test_workflow.py` already did the right thing
(`monkeypatch.setattr(engine, "FM_DECISION_JOURNAL", False)`).

## Fix

- Purged the 423 fixture rows (backup at `/tmp/opencode/fm_decision_journal.bak.jsonl`;
  file is gitignored, hygiene tests only require present + ignored + untracked).
- Stubbed the write in the leaking test:
  `patch("ai.decision_journal.append_pending_entry", ...)` around the
  `process_candidate` call. Verified: full suite runs leave the journal at 83
  lines, 0 TESTCAL.

## Rule

Any test that reaches real `process_candidate`/`run_signal_pass` must stub
`append_pending_entry` or set `engine.FM_DECISION_JOURNAL=False` — the offline
script (`scripts/test_offline.py`) redirects via `FM_DECISION_JOURNAL_JSONL`,
but plain `pytest` (the README gate) uses the live `.env`. See
[[decision-journal-2026-08-21]] for the journal path and Phase A/B layout.

## Left open (deliberately not fixed)

- `logs/decision-traces.jsonl`: all 1281 `outcome` fields null by design —
  `trace_line` writes `outcome=None` and no resolver was ever built. Building
  outcome reconciliation is a feature, not a fix; skipped.
- `signals/calibration.py`: still `INSUFFICIENT_LABELS` (109 < 200, report
  stamped 2026-08-22). Real resolved labels are now countable (80 with returns);
  do NOT lower `min_labels` without a calibration review.
- 7 pre-existing suite failures unrelated to this fix: 5× `test_phase2_flags.py`
  (assert code defaults while live `.env` has Phase-2 flags on), 2×
  `test_core_engine_safety_closure_acceptance.py` (need scratch mongo/network).
- Live Mongo `fm_decisions` collection likely still holds TESTCAL docs — left
  untouched (needs a deliberate ops pass, not a test fix).
