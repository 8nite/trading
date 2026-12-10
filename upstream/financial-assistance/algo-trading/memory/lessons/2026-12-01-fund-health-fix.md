---
title: Fund manager health check 2026-12-01
date_modified: 2026-12-10
tags: [fund-manager, health, fix, test-isolation, calibration]
status: active
related: [[lessons/2026-11-24-test-fixture-journal-leak]], [[lessons/2026-11-26-test-env-isolation-repair]], [[lessons/2026-09-15-llm-debate-veto]], [[signal-calibration-2026-08-21]]
---

# Fund manager health check 2026-12-01

Health: suite 989 passed / 2 failed (ephemeral mongo 27118 refused under full-run load; both pass solo — infra flake, not assertion). Logs clean, env guard OK, upstream SQLite fresh (2026-12-01).

Fixed (no behavior change to trade logic):
- `execution/risk.py` — `get_trading_client(paper=True)` hardcoded; risk/account could read paper account while orders used live URL. Now mirrors `execution/orders._paper_mode()` (URL wins, default paper). Duplicated, not imported (orders imports risk — circular).
- `etl/candidates.py` — import-time `int(os.getenv)` crash, sqlite fd leak (no finally), `IN ()` syntax error on empty tickers, `c["symbol"]` KeyError, unguarded `json.loads` (single poison doc killed whole ETL). Now: `_safe_int_env`, `with sqlite3.connect`, empty-ticker early return, corrupt-doc skip, non-dict guard, score coercion.
- `execution/close_position.py` — added `--dry-run` (prints cancel+sell plan, submits nothing). Previously one typo'd ticker = live market sell.
- `ai/agent.py:277` — bare `except:` → `except Exception:`.
- `signals/agents/debate.py:1198` — `except Exception: pass` → `log.debug`.

Deliberately NOT changed:
- Debate veto SPOF — actually mitigated: `signals/engine.py:652` maps `llm_provider_fallback` → `blocked_data/research_unavailable`, not `blocked_debate` veto. Outage no longer masquerades as thesis rejection.
- Stale `data/calibration.json` (2026-08, 109 labels <200) + mirofish forecast — ops refresh, not code. Journal now 126 real / 0 TESTCAL, still <200 so stay uncalibrated.
- Live `fm_decisions` TESTCAL rows — FIXED 2026-12-03: backed up 423 docs to `/tmp/opencode/fm_decisions_TESTCAL_bak.jsonl`, `delete_many({ticker:TESTCAL})` → 549→126 total, 0 TESTCAL/0 test-run, matches JSONL 126/0. Re-ran `test_milestone3+workflow` 36 passed with zero re-leak (stub holds).

Verified: `env_guard OK`, imports OK, `risk._paper_mode()==orders._paper_mode()==True`, full suite 990 passed / 1 failed (scratch-mongo 27118 refused, env-gated, not assertion), SQLite fresh 2026-12-03, journal fresh 2026-12-02.

Recheck 2026-12-08: suite 990 passed / 0 failed / 4 skipped after test-only fix (`test_val_state_005` now `pytest.skip`s when scratch mongo unreachable instead of failing). Journal 158 rows (119 resolved / 39 pending, 0 TESTCAL, stub holds); pending 12-02..12-07 within 5-day horizon, resolves on tonight's run — normal, not stuck. Calibration still uncalibrated (109 labels <200) — correct. Flags: `FM_DECISION_JOURNAL=on`, `FM_RISK_DEBATE=on`, `CALIBRATION_MODE` off, `FM_MIROFISH_TILT_ENABLED=1`. `k8s/` fully git-ignored (machine-local); `secret.yml` holds live creds, stays untracked.

Recheck 2026-12-10: prior 7 files were uncommitted (fixes live in worktree only) — committed as b8c24d6. Health holds: `env_guard OK`, imports OK, `risk._paper_mode()==orders._paper_mode()==True` (SQLite fresh 2026-12-10, 182MB), veto `llm_provider_fallback→blocked_data` intact, 0 bare-excepts, targeted suites 133 passed (journal+safety) + 70 passed (candidate/risk/close) + 1 new parity guard. New: `tests/test_paper_mode_parity.py` pins risk/orders parity across 4 URL/flag combos (prevents live/paper split regression). `config/` empty is expected (no code refs). Calibration still uncalibrated — correct per policy.

Recheck 2026-12-10 (sweep P1): `risk.check_existing_position` was fail-open (`except: pass → True`). Fixed fail-closed: definitive 404 / "no position" text → True ok; any other broker error → False `broker_state_unknown` (lazy `_is_broker_not_found` import, no new cycle). Silent best-effort `except: pass` → `log.debug` in `risk.py` snapshot/regime, `sleeves/__init__.py` attribution, `core_sleeve.py` version fallback. Offline gate 5 failed / 987 passed — same 5 fail on clean tree (pre-existing order-dependent; chandelier pair passes solo), not a regression.

Related: [[lessons/2026-11-24-test-fixture-journal-leak]] (TESTCAL root cause + stub), [[lessons/2026-11-26-test-env-isolation-repair]] (env-gated failures), [[lessons/2026-09-15-llm-debate-veto]] (veto SPOF), [[signal-calibration-2026-08-21]] (stay uncalibrated <200 labels).
