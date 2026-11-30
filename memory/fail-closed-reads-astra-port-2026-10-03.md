---
title: Fail-closed reads ported from astra-quant-agent
date_modified: 2026-10-03
tags: [fail-closed, data-quality, ai-team, health, circuit-breaker, astra]
status: active
related: [ai-team-dashboard-2026-08-04, ai-team-llm-decisions-2026-08-08, oversight-v2-2026-07-22]
---

# Fail-closed reads (astra port 2026-10-03)

Ported the single highest-value pattern from `0xethanq/astra-quant-agent`
(`docs/FAILURE_SEMANTICS.md`): **read failure ≠ absence**. A failed read must
never render as an empty/healthy fact. Verdict on the repo itself: not worth
adopting (1-month-old, single author, AGPL+Commons Clause, no audited
backtest, OKX-only crypto — zero overlap with MT4/FM/HSI/Polymarket). The
failure-semantics discipline ports cleanly; the trading engine does not.

## Rule (one line)

`not-exists` = legal empty (silent). `exists-but-unreadable` = unknown —
fail-closed (throw / `down` / `503`) or continue-with-disclosure, never
coerce to `[]` / `null`-as-healthy / `0`.

## Fixes (all in this repo, no new deps)

1. **`lib/health.ts` news false-`ok`** — `news.status === "fulfilled"` had no
   null check, so `cachedNewsLatest().catch(() => null)` → fulfilled(null) →
   `age = undefined` → reported `ok`. Now `fulfilled && news.value`, falls
   through to the existing `down` branch like fund/social/poly.
2. **`lib/ai-team.ts` 7 readers throw on DB error** (was `catch → []` /
   `{0,0,0}`) — `getDecisions`, `getBriefs`, `getPendingApprovals`,
   `getApprovedUnexecuted`, `getApprovalHistory`, `getApprovalCounts`,
   `getFixAudit`. Most dangerous was `getPendingApprovals` → `[]` reading as
   "queue empty" to operator + host executor. Page already handles report
   rejection via `allSettled` error card (`app/ai-team/page.tsx:386-398`).
3. **`app/api/ai-team/approvals/route.ts` → 503 on read failure** — host
   pre-check/executor callers must detect unknown-queue via status code, never
   misread 200+`[]`. Host wrappers should treat non-200 as entries-blocked.
4. **`lib/mongo.ts` `cbReadOk` flag + `lib/health.ts` / `lib/actions.ts`
   consumers** — `circuit_breaker_state` read failure no longer conflates with
   "no doc" (null). `cbReadOk === false` → health `down` ("circuit breaker
   state unreadable") + warning action item `fm-circuit-breaker-unknown`.
   Type field optional so existing test mocks still compile.

## Deliberately NOT ported (YAGNI here)

- **Prompt zone caching** (volatility-ordered zones, shared-prefix broadcast,
  session affinity, float anti-jitter): pays at 96 LLM calls/day with a
  council; this dashboard makes zero direct LLM calls (jobs live host-side in
  `~/financial-assistance/scripts/ai-team/`, ingested via
  `/api/ingest/decision`). If host daily jobs grow to multi-seat debate, apply
  there: 2 zones (frozen SYSTEM + daily USER, fixed key order, pre-rounded
  floats, missing = `--`), one `ephemeral` breakpoint, affinity id
  `sha256(model + system[:300])`.
- **`cache.ts` unconfigured sentinels** (`!configured ? []/null`): consumers
  already branch on `isMongoConfigured()` in health; page-level `[]`-as-flat
  is display-only, lower stakes than the four above.
- **Full CB-quote `down` in `dataquality.ts` fundChecks**: fundChecks doesn't
  read CB; health + actions coverage is sufficient.

## Host-side fail-closed (done 2026-10-03, in canonical home)

`/api/ai-team/approvals` now 503s on DB error. Host callers audited —
both fetch sites already fail-closed via `curl -sf`:

- `scripts/ai-team/ai-team-common.sh ai_precheck`: 503 → curl fails →
  `{"error":"unreachable"}` fallback (never 200+`[]`). `snapshot.py _load`
  renders it `- ABSENT: approvals/executions` (verified live).
- `scripts/ai-team/approval-executor.sh`: 503 → `PAYLOAD` empty → "skip",
  exit 0. Nothing executes on unknown queue.

Remaining hole was prompt language (LLM could read `{"error":...}` as
empty): added one fail-closed RULES bullet to each generated prompt in
`ai-team-common.sh` (`ai_brief_agent`: error-shape = UNKNOWN queue, do NOT
assume empty, do NOT re-propose possibly-pending items, record in errors;
`ai_decision_agent`: weight toward HOLD/REVIEW, note in errors). Verified:
`bash -n` clean, snapshot ABSENT rendering proven, both generated prompts
contain the new lines. `emit-brief.py` fallback `"pending_approvals": []`
is correct as-is (the brief's *own new proposals* — none when agent failed).
