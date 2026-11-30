---
title: Mirror tape-bound confirm fails — 2026-10-29
date_modified: 2026-10-29
tags: [polymarket, mirror, paper-realism, live-gates]
status: active
related: [live-halt-and-resume-plan-2026-10-25, real-money-pilot-checklist-2026-09-30]
---

# Mirror `--tape` bound (read-only, script-only)

`scripts/mirror_live.py` gained `--tape <dump.json>`: parses `auto_skip`
notes (API `/api/engine/tape` shape or raw `engine_tape` rows incl.
`meta_json.reason`) and reports `tape_confirm_fail` + rate vs taker buys,
with a WARN when >1% (kill-rate MC may understate venue friction).

- Closes open work item 2026-10-25 ("confirm-fail modeling") at report
  level. `ponytail`: report-only, never auto-adjusts `--kill-rate`.
- Backward compatible (`--tape` unset = old output exactly).
- Verified: synthetic 2-taker + 3-event tape run green; 19 related tests
  pass (2 pre-existing errors: `flask` missing in sandbox env, untouched).
- Usage: `curl -s 'https://polymarket.nexvision.cc/api/engine/tape?limit=500' > /tmp/tape.json`
  then `HTTP_PROXY=... HTTPS_PROXY=... python3 scripts/mirror_live.py
  --fills ... --gamma-cache ... --tape /tmp/tape.json --draws 200`.

Not started (needs book snapshots first): live-native exit rule
(TP ≥75–80¢ / cut <15¢) and depth-keyed kill model.
