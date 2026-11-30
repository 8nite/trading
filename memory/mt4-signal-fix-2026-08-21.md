---
title: MT4 Signal Pipeline — Oversight Classification & Detector Fixes
date_modified: 2026-08-21
tags: [mt4, oversight, classification, detectors, reconciliation, stuck-pending, execution-gap, publish-failure]
status: active
related: [INDEX, orphaned-decision-engine-2026-08-21]
---

# MT4 Signal Pipeline — Oversight Classification & Detector Fixes

Fixed the dashboard's reconciliation classification and detectors. Part of M4 (oversight) in the multi-milestone MT4 signal pipeline fix.

## Changes

### lib/mt4.ts — Classification fix (D20, H6m)

- **Reversed classification order**: check acknowledgement/position BEFORE ACTIVE. Previously an acked-but-still-ACTIVE signal was mislabeled `pending`.
- **CONSUMED/FILLED → executed** (explicit terminal statuses)
- **EXPIRED/CANCELLED → missed** (when no ack/pos)
- **ERROR/REJECTED → named `error` bucket** (not lumped into `unknown`)
- **Unknown status → named `unknown` bucket** — always counted
- **`total = executed + missed + pending + error + unknown`** (was `signals.length`, which silently excluded unknown-status signals)
- **`getMT4RuntimeLogs` removed** — targeted 404 endpoint `/api/v1/runtime/logs`. Replaced with `getMT4Logs` pointing at `/api/v1/logs`.
- Exported `MT4ReconSummary` type

### lib/actions.ts — Detectors (D21, D22, D26)

- **Stuck-pending detector (`mt4-stuck-pending`)**:
  - Named constant `STUCK_PENDING_HOURS = 24` (not inline literal)
  - Fires when unacknowledged ACTIVE signal age ≥ threshold
  - Severity escalates: warning at 1× threshold, critical at 2×+
  - Suppresses on decline notes in `acknowledged_by[]` (H5: "same-direction skip", "one_trade_at_a_time")
  - Zombie ACTIVE past 24h poll clamp still fires
  - href: `/mt4-signals`

- **Execution-gap detector fix (D21)**:
  - Removed `slice(0, 50)` row cap — counts ALL in-window signals
  - No source filter added (would break engine signals)
  - Time window: `EXEC_GAP_WINDOW_DAYS = 7` (explicit, named in detail text)
  - Silent when no gap

- **Publish-failure detector (`mt4-publish-failure`)**:
  - Fires when `publish_failures > 0` in social trade state
  - Silent when 0 failures
  - Severity: warning
  - Exported `buildPublishFailureItem()` for direct unit testing

- **EA-silent detector (`mt4-ea-silent`)**:
  - Uses agent `age_seconds` (not log absence — H2-safe)
  - Fires when observed agent > 1h stale and market is open
  - Severity: critical at > 2h, else warning

- **mt4-ea-open-price-bug corrected (D26)**:
  - Removed "v2.09 push pending" text
  - States positions are historical/unrecoverable
  - Notes live EA is v3.04

### lib/social.ts

- Added `publish_failures: number` to `SocialTradeState` type
- `getSocialTradeState` now returns the field from the pushed state document

### app/mt4-signals/page.tsx

- **Symbol Specs fix (D24)**: reads from nested `s.spec` (was reading top-level, which was always undefined → all dashes)
- **Exec-rate fix (H6n)**: shows "n/a" when `executed + missed === 0` (was `|| 1` giving "0%")

### app/api/mt4/route.ts

- Added SPX500 to spec symbols list (was 4, now 5 — matching the page)

### memory/

- Created `orphaned-decision-engine-2026-08-21.md` documenting the decision engine as non-functional
- Created `mt4-signal-fix-2026-08-21.md` (this file)
- Updated `INDEX.md` with new memory refs and detector descriptions

## Follow-up (same day): `cancelled` bucket — missed-trade de-noising

User reported "a lot of missed trades" on the dashboard. Root cause: the D20
classification counted three noise classes as `missed`:

1. **CLOSE-action signals expiring unconsumed** (~17:15Z daily, social-svc time-stop
   close instructions — not entry trades; EA correctly never opens anything)
2. **CANCELLED with `cancel_reason`** ("stale entry price", "live test cleanup",
   v3.04 pre-install discard window) — pulled upstream before ever being offered
3. Test sources (`debug-test*`, `poll-test`) — left counted (aging out; a source
   blocklist would be config creep for 4 rows)

Fix:
- **lib/mt4.ts**: classification extracted to exported pure `classifySignals(signals,
  positions)`; new outcome `"cancelled"` + summary bucket for classes 1–2.
  `total = executed + missed + cancelled + pending + error + unknown`.
- **lib/actions.ts**: exec-gap detector applies identical exclusions (shared rule).
- **app/mt4-signals/page.tsx**: "⊘ N cancelled/n-a" in summary line + grey CANC badge.
- **tests/oversight.test.ts**: imports production `classifySignals` directly (the
  duplicated inline copy is deleted — it was drifting by design).

Live verification (last 50): 24 executed / 13 missed / 13 cancelled — genuine misses
halved vs the old view. The remaining 13 ARE real execution gaps (XAUUSD ×4 cluster
Aug 6, overnight Aug 19 BTCUSD/WTI/XAUUSD, USDINDEX) — those live upstream in
signal-algo-trade EA consumption, not in this dashboard.

Deployed as image `mt4-recon-noise-20260821`.

## Tests

29 vitest tests in `tests/oversight.test.ts` covering:
- Classification: all status → outcome mappings, bucket sum invariant
- Stuck-pending detector: threshold, fire/silent, decline-note suppression, zombie, severity escalation
- Execution-gap detector: no row cap, time window, social-svc counted, silent when no gap
- Publish-failure detector: fire/silent/null-state, severity
- Open-price-bug: no v2.09 mention, states unrecoverable
- System invariant: not-executing state yields ≥1 warning/critical
- Pre-existing detectors still fire
