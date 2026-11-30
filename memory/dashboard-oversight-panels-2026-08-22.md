---
title: Dashboard Oversight Panels (architecture E1)
date_modified: 2026-08-22
tags: [dashboard, oversight, exit-quality, calibration, risk-gate, decision-journal, mt4, hsi, fund-manager, ai-team]
status: active
related: [INDEX, oversight-v2-2026-07-22, mt4-signal-fix-2026-08-21, social-gates-v3-2026-08-22]
---

# Dashboard Oversight Panels (2026-08-22)

Mission M4 `dash-oversight-panels` — the four E1 oversight surfaces, their data
sources, and degradation behavior. Committed as `f092c88`.

## Panels

| Page | Panel | Data source | Empty state |
|---|---|---|---|
| `/hsi-options` | Exit Quality (last 14 days) | journal `kind=monitor` rows in `hsi_trades` (via push-hsi.py, fields pass through verbatim) | "No exit-quality events in the last 14 days." |
| `/fund-manager` | Calibration Report + Recent Lessons | `fm_calibration_report` (latest doc) + `fm_decisions` resolved-with-lesson | "Calibration report not generated yet…" / "No lessons recorded yet…" |
| `/mt4-signals` | TradingState badge + Risk-Gate Denials (recent) | signal-api `/healthz` `risk_gate{}` + `/api/v1/logs` classified denials | muted `state unknown` badge / "no risk-gate denials logged" |
| `/ai-team` | Decision Journal — pending → resolved | `fm_decisions` pending/resolved cards | "No decision-journal cards yet (FM_DECISION_JOURNAL flag off or no decisions journaled)." |

## Libs

- **`lib/hsi.ts`** — `extractExitQualityEvents(rows, limit=30)` +
  `getHSIJournalRows(days=14)`. Event classes: throttle blocks
  (`REASON_MIN_HOLD_BLOCK`, `REASON_NOISE_BAND_BLOCK`) and giveback/bypass
  closes. Routine CLOSED monitor rows (plain TP/stop exits) are deliberately
  NOT events — they already render in the trades table.
- **`lib/mt4.ts`** — `classifyMT4Denials(logs)` accepts BOTH denial encodings
  the Go server produces: key=value text after "denied by risk gate" AND a
  JSON-object message body carrying `denial_code`/`reason`. JSON rows take
  their timestamp from inside the body (envelope ts = ingest time); rows with
  no timestamp sort last. `getRiskGateDenials(limit=200)` degrades to `[]`.
  `KNOWN_MT4_DENIAL_CODES` mirrors signal-api `internal/riskgate/codes.go`.
- **`lib/fm-oversight.ts`** — reads `trading_dashboard` FIRST then
  `algo_trading` for both collections. Reason: the dashboard Mongo credential
  (`dashboard` user) is read-only on algo_trading but readWrite on
  trading_dashboard; dev validation seeds live in trading_dashboard, and when
  the host starts persisting under algo_trading those win. Weight keys are
  normalized host-side: FM artifacts use `fund`/`tech`/`news`, the UI shows
  fundamental/technical/news.

## MT4 page structure note

The Risk-Gate Denials section renders OUTSIDE the `{h && …}` block so denials
+ empty state still appear when the health probe fails (e.g. stub down).
Previously everything below the error banner vanished with it.

## Dev verification recipe

- Seed HSI: POST `/api/ingest/hsi` (public path, `x-api-key: $INGEST_API_KEY`
  from `.env.local`) with a day-doc whose trades carry kind=monitor rows.
- Seed FM fixtures: write `fm_calibration_report` (shape =
  signals/calibration.py artifact: method/a/b/thresholds/weights/curve/
  skip_code/calibrated/n_labels/timestamp) + `fm_decisions` docs into
  `trading_dashboard` DB via port-forwarded Mongo.
- MT4 panels: run a loopback stub (or scratch signal-api) on 3110 serving
  `/healthz` with `risk_gate:{enabled,trading_state}` and `/api/v1/logs` with
  seeded entries; restart dev as `SIGNAL_API_BASE_URL=http://127.0.0.1:3110 npm run dev`.
  NEVER validate against the live signal-api.
- Auth (FIXED 2026-08-28, `lib/login-redirect.ts`): dev login now resolves the
  redirect origin from the request Host — localhost logins stay on localhost and
  set `td-session` directly; prod still uses `DASHBOARD_URL`. Cookie fallback
  (`td-${len}-${first4}` of DASHBOARD_PASSWORD) still works for scripted checks.

## Rollback

Revert commit `f092c88` (single-commit feature). No flags/env changes on live
paths; all four panels are read-only surfaces over existing data flows.
