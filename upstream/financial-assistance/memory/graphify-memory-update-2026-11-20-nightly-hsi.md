---
date_modified: 2026-11-20
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# Graphify Update Nov 20 (nightly HSI): HSI 5h20m silent stall + s5 PUT +152 HKD banked

## Trigger

Background KB refresh for ended session `ses_e05d212dfffewCuO8F73MiQnzz`
(same session as the 11-20-main/eod/nightly-mt4/nightly-fm records, post-20:25-EST-stamp delta).
One file landed after the stamp, skimmed via shell (no transcript):
`memory/ai-team/2026-11-20-nightly.md` grew 201 → 316 lines — whole HSI
nightly-heal section appended, run 20:44 EST / 01:44Z 11-21.
FM section (lines 121–201) re-verified already-covered by
[[graphify-memory-update-2026-11-20-nightly-fm]]; MT4 section (lines 9–119)
already-covered by [[graphify-memory-update-2026-11-20-nightly-mt4]].

## Distilled findings (new vs [[graphify-memory-update-2026-11-20-nightly-fm]])

- NEW critical (settled fact, carried from morning brief): **5h20m silent
  stall wiped 22 of 28 HKT decision slots** (21:45–03:05 EST / 02:45–08:00
  UTC) — fetch + monitor both exit=124, ~50 cron slots never forked, zero
  alerts fired. Book was flat so no live-risk event, but a blind monitor
  with an open position is the standing hazard. Root cause UNDETERMINED
  (host-sleep favored weakly over OpenD hang; journald forensics out of scope).
- NEW banked: s5 explore PUT **take-profit +152 HKD broker-confirmed** pre-stall
  (02:15 UTC); what ran was clean — 6/6 full-schema HOLDs in-band
  (0.4850–0.4910), 0 fired → 0 fired-but-unfilled, journal 0 open ==
  dashboard 0 == orphans {}. Post-recovery runs (08:15–08:45 UTC) clean.
- NEW standing gap (approved but unbuilt): **no watchdog or alert surfaced
  the stall** — signal runs use `--notify-mode never`, telegram path
  unverified. Human approved `hsi.watchdog-2026-11-20` (manual_only, expires
  2026-11-21T09:42:38Z); executor 04:45 EST reported needs-agent (new
  alerting code, outside §hsi allowlist) → recorded outstanding, not
  re-proposed, not implemented. Next silent stall will be equally silent.
- Context (verified benign): `hsi-pnl-reconcile-s1-cap-2026-11-20` landed
  today — s1 `max_qty: 1` cap + `MAX_STALE_DAYS` 3→5; post-change runs all
  exit-0 full-schema in-band. Standing ~10min push-miss repeated (info).
  Cross-system fragments independently re-verified: EOD $95,508.64,
  push-stocks asOf 11-20, SIP-403 → yfinance fallback benign.
- Inline semantic extraction (host-agent, no-key flow): new entities are
  continuations (hsi-silent-stall-5h20m, s5-put-tp-152hkd,
  hsi-watchdog-approved-unbuilt); edges to nightly-mt4 + nightly-fm records below.

## Decision (stamp, narrow)

- One nightly-HSI record warranted: HSI-heal half is the only un-distilled
  post-stamp delta; FM + MT4 halves carried, not re-distilled.
- `memory/graphify-out/manifest.json` re-stamped directly for this record +
  `MEMORY.md` index row (md5 content hash, host-agent extraction — no
  headless extract on docs per host rule). ai-team brief itself stays
  unstamped per #2015 rule.
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[graphify-memory-update-2026-11-20-nightly-fm]]
- [[graphify-memory-update-2026-11-20-nightly-mt4]]
- [[graphify-memory-update-2026-11-20-eod]]
- [[graphify-memory-update-2026-11-19-nightly-fm-hsi]]
- [[MEMORY]]
