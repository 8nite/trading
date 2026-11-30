---
date_modified: 2026-11-06
tags: [graphify, tooling, memory-graph, learned-pattern, ops, fund-manager, advisory-decision]
status: active
---

# graphify memory --update 2026-11-06 (decisions): advisory all-HOLD ×4d, UTHR engine-BUY vetoed

## Trigger

Background KB refresh for ended session `ses_e4fb13b34ffeuM0wPCoR463Q5H`.
No transcript source was provided — nothing skimmed, nothing invented. Delta
since the 13:17 EST 11-06 stamp includes untracked
`ai-team/decisions/2026-11-06.md` (advisory, 13:17 EST run, never stamped).
Inline semantic extraction by the host agent; manifest stamped directly
(no headless extract on docs per host rule).

## Distilled findings (source: [[ai-team/decisions/2026-11-06]])

- Advisory all-HOLD unchanged ×4d: INGR 0.62 / NFG 0.60 / UTHR 0.66 (same as
  11-03/11-04/11-05). No BUY (signals=0, no debate ran), no SELL (no
  thesis ≤ 4 + overlay declined), no REVIEW (every block attributable).
- UTHR engine-BUY vetoed twice over: composite 0.4084 clears 0.35 (trending,
  tech +0.649, social overlay +0.3584) but no-re-buy skip → no signals row
  (watchlist-only block) and no debate → debate-veto block (needs BUY/
  STRONG_BUY + avg_conf ≥ 0.65). TILE tech-momentum-win lessons resemble this
  print but cannot override blocks — precedent that resemblance is not a gate.
- INGR 0.1507 below 0.35 (ranging, tech −0.355); −13.1% AUTO-EXIT trip
  declined twice today as thesis-intact (`fund_score=0.414`, "normal
  volatility") — guard-treated volatility, not SELL evidence. Concentration
  warn carries: INGR 52% / NFG 42% (risk-cap warn, no adds).
- NFG re-eval missing output 22nd session (10-08→11-06, zero "Processing NFG"
  lines) — flagged pipeline gap, held as HOLD per missing-data rule.
- Rule sweep: breaker pass (pretrade dd 3.23% < warn 5%, kill no; Mongo
  singleton 11-02 agrees — cron card is the fresher read, durable convention);
  cooldown30d pass (last filled BUY FSS 08-20, 78d; NVDA 10-14 sell is not a
  buy-cooldown hit, TSFA excluded NVDA in-log); cancel-memory/2-per-day/
  no-day-trade/weights/news-context/router-cost ($0.00, 0 llm_calls 24h)/
  family-cap all pass; thesis-close + risk-cap warn.
- Inline semantic extraction (host-agent, no-key flow): entities =
  {Nov06-advisory-HOLD-x4d, UTHR-engineBUY-double-veto, INGR-stop-declined-x2,
  NFG-gap-x22, cron-card-fresher-than-singleton};
  edges = {no-rebuy -blocks-> signals-row -blocks-> debate -blocks-> BUY,
  resemblance-to-TILE -cannot-override-> blocks, stale-singleton + live-card
  -agree-> breaker-pass}.

## Decision (stamp, narrow)

- One new topic file warranted: this run record (inline extraction above).
- Manifest stamped directly for the source brief + this record.
- `MEMORY.md` index extended with this row.

## Related

- [[ai-team/decisions/2026-11-06]]
- [[graphify-memory-update-2026-11-06-eod]]
- [[graphify-memory-update-2026-11-06-main]]
- [[graphify-memory-update-2026-11-04-decisions]]
- [[graphify-memory-update-2026-11-03-decisions]]
- [[fundmanager-calibration-policy]]
- [[MEMORY]]
