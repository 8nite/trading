---
title: MT4 social publisher — CLOSE 409 UNKNOWN_POSITION terminal disposition
date_modified: 2026-08-24
tags: [mt4, social-signals, publisher, risk-gate, ledger, unknown-position, live-followup]
status: active
related: [mt4-signal-fix-2026-08-21, social-gates-v3-2026-08-22, mission-trading-systems-2026-08-22]
---

# CLOSE 409 UNKNOWN_POSITION → terminal ledger disposition (2026-08-24)

## Symptom (live, found Mon 2026-08-24 22:21Z)
Every cron run since Fri 2026-08-22 repeated:
```
EXIT BTCUSD: time stop (77h >= 48h)
publish failed CLOSE BTCUSD (time-stop): HTTP 409 {"denial_code":"UNKNOWN_POSITION",
  "denial_reason":"no open position for BTCUSD to close", ...}
CLOSE publish failed for BTCUSD — trade remains OPEN for retry
```
The Friday 21:45 OPEN had been cancelled pre-EA-install; zero MT4 positions existed;
`/api/v1/positions` showed 0 OPEN. The two phantom OPEN rows in the local ledger
(`~/.cache/social-trades/social-trades.json`) gated all new OPEN publishes via the
per-symbol one-trade guard + open-position block → zero signals published Monday
despite spike=True readings, blocking live-verify's fresh social signal.

## Root cause
M1's ledger-honesty fix correctly keeps a trade OPEN when a CLOSE publish fails,
but treated ALL failures as transient. The server's risk-gate denial
(`RISK_GATE_ENABLED=true`, deployed with image `mission-20260822`) returns
HTTP 409 `{"success":false,"denied":true,"denial_code":"UNKNOWN_POSITION",
"denial_reason":...,"correlation_id":...}` (`internal/api/server.go` step 2b;
codes in `internal/riskgate/codes.go`). UNKNOWN_POSITION is TERMINAL evidence the
MT4 position does not exist — retrying cannot change it. Other codes
(TRADING_HALTED, TRADING_REDUCING, DAILY_SIGNAL_CAP, RATE_LIMITED,
DUPLICATE_SIGNAL, LOT_EXCEEDS_CAP, CLOSE_EXCEEDS_POSITION) plus 5xx/timeouts/
URLError remain transient/refusable → M1 semantics (OPEN, retriable) preserved.

## Fix (scripts/social-signals.py, working tree → next cron run picks it up)
1. `publish()`: parses the untruncated HTTP error body; when it carries
   `denial_code`, surfaces `res["denied"] / res["denial_code"] / res["denial_reason"]`
   alongside the existing `error/http_status/error_body`.
2. Close-result handling gained a terminal branch BEFORE the generic failure
   branch: `denial_code == "UNKNOWN_POSITION"` → trade marked CLOSED with
   `close_reason="unknown-position-orphan"` + `closed_at`; trace decision
   **`close-orphan`** (reason `"<exit-reason> + unknown-position"`; inputs carry
   `denial_code`/`denial_reason`; outcome_ref = open signal id); loud log line.
   NOT counted in `publish_failures` (it is a resolution, not a publish failure).
3. Retryable-failure traces now also carry `denial_code` for diagnosability.

## Reconciliation of the stuck state
No data surgery needed: on the next cron run each phantom trade's time-stop CLOSE
hits UNKNOWN_POSITION once → terminal disposition → never retried again (the
trade is no longer status OPEN). New OPEN publishes resume immediately after.

## Verification (feature `publisher-unknown-position-close`)
- pytest test-first: new class `TestCloseUnknownPositionTerminal` (5 cases):
  (a) 409 UNKNOWN_POSITION → CLOSED orphan reason + close-orphan trace +
  publish_failures==0; (b) other denial code (TRADING_HALTED) stays OPEN per M1;
  (c) 500/429-RATE_LIMITED/URLError stay OPEN; (d) subsequent run makes NO further
  CLOSE attempt; (e) 2 phantoms resolve in one run and a spike=True WTI OPEN publishes.
- Full suite green: **84 passed** (was 79).
- Local signal-api harness (port 8180, RISK_GATE_ENABLED=true): reproduced the exact
  live 409 body; drove the publisher's own `publish()` (isolated payload, never main()):
  CASE_A BTCUSD CLOSE → denial_code surfaced; CASE_B WTI CLOSE (position exists) →
  success; CASE_C same-key retry → duplicate:true (M1 idempotency intact).

## Gotchas for future workers
- The 409 body shape from the risk gate (`{"denied":true,"denial_code":...}`) differs
  from the older risk-engine refusal (`writeError` → `{"error":...}`); publish()
  surfaces BOTH (`error` always; `denial_code` only for gate denials).
- `close-orphan` is a NEW trace decision value; the ingest route stores `decision`
  as a free-form string (40-char cap), so no schema change is needed. If an oversight
  detector ever wants to alarm on orphans, key off decision == "close-orphan".
- Do NOT increment `publish_failures` for the terminal branch — the dashboard
  `mt4-publish-failure` detector fires when that counter > 0.
