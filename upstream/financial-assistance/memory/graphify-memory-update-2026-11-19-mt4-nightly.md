---
date_modified: 2026-11-19
tags: [graphify, tooling, memory-graph, learned-pattern, ops]
status: active
---

# Graphify Update Nov 19 (mt4-nightly): SPX500 −4.2R gate breach, disable proposed

## Trigger

Background KB refresh for ended session `ses_e0cbea752ffeqZgcwAuyCCSrqx`
(same session already distilled in [[graphify-memory-update-2026-11-19-eod-nightly]]).
No transcript source was provided — nothing skimmed, nothing invented.
One file landed after the eod-nightly stamp, skimmed via shell (head/tail):
`memory/ai-team/2026-11-19-nightly.md` (20:04 EST MT4 nightly heal brief).
FM legs (morning/main/eod/decisions) already distilled — not re-distilled.

## Distilled findings (new vs [[graphify-memory-update-2026-11-19-eod-nightly]])

- NEW critical: dashboard detector `mt4-spx500-override` fires critical —
  SPX500 net **−4.2R over last 20 trades < −4R floor** (sizing-invariant R gate
  in force since 2026-10-28). Registry maps to `mt4.disable-strategy`
  (manual_only) → rollback **proposed, not applied**:
  `mt4.spx500-disable-2026-11-19`, expires 2026-11-21T01:04:35Z.
  behavior_status = broken per registry aggregate rule. Risky budget 0/3 spent.
- Tension carried, not resolved: standing 2026-09-30 user directive (learning
  volume beats selectivity) vs sizing-invariant R-gate; detector declares,
  human decides. Durable rule: gate breach is a proposal trigger, never an
  autonomous action.
- WTI bleed continues (15% WR last-20, −$386.34; below 25% design band, above
  10% disable floor → monitor). 15 signals expired unexecuted / 7d (worst
  USDINDEX 14) = unchanged H1 M1-only-poll EA pattern, report-only. BTCUSD =
  100% of MT4 gross (0.03 lots, single-open book, info only). Store guard still
  breached (21.5M vs 20M, trim owned by 04:00Z compactor, carried).
- Observability lesson (durable, outside MT4 fix allowlist → recorded, not
  acted on): `ai-team-cron.log` tail is 103 lines of shell errors —
  `ai-team-common.sh:204` syntax error (`REPORT ABSENT`), `mt4-daily.sh:55`
  (`published: command not found`), `mt4-decision.sh:60` (unquoted multi-word
  vars → `SignalTrader:` / `api-strategy-engine: command not found`). FM
  morning/main/eod briefs still emitted (partial damage); mt4-daily/decision
  output suspect. Flag for dashboard/script maintainer.
- Late-pipeline verification clean: FM EOD snapshot flushed ($95,522.51);
  social-signals XAUUSD bar-quality warning (23:15Z, 72% density) cleared by
  00:45Z; signal-api `/healthz` 200 (correct public path is `/healthz`,
  `/api/healthz` 404 is expected). Approval-executor single transient skip
  18:02 EST (dashboard unreachable), no proposal.
- Inline semantic extraction (host-agent, no-key flow): new entities are
  continuations (SPX-R-gate-breach, spx500-disable-proposal, WTI-bleed,
  store-guard-breach, brief-pipeline-script-bugs); edges to eod-nightly + main
  records below.

## Decision (stamp, narrow)

- One mt4-nightly record warranted: this file (nightly numbers new; FM legs
  already covered, not re-distilled).
- `memory/graphify-out/manifest.json` re-stamped directly for this
  record + `MEMORY.md` index row (md5 content hash, host-agent
  extraction — no headless extract on docs per host rule). ai-team briefs
  themselves stay unstamped per #2015 rule.
- `memory/graphify-out/consolidated.json` refreshed via
  `retain.py --consolidate` (local, deterministic);
  `memory/.last-graphify` touched.
- `MEMORY.md` index extended with this row.

## Related

- [[graphify-memory-update-2026-11-19-eod-nightly]]
- [[graphify-memory-update-2026-11-19-main]]
- [[graphify-memory-update-2026-11-19-morning]]
- [[graphify-memory-update-2026-11-18-nightly-detail]]
- [[MEMORY]]
