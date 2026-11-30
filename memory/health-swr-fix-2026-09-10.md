---
title: /ai-team error audit + health stale-while-revalidate fix
date_modified: 2026-09-10
tags: [ai-team, health, api, swr, deploy, bugs-fixed, precheck]
status: active
related: [ai-team-fixes-2026-09-09, k8s-deploy-2026-07-22, ai-team-dashboard-2026-08-04]
---

# /ai-team error audit + health SWR fix — 2026-09-10

User reported "many error msgs" on https://trading-dashboard.nexvision.cc/ai-team.
Audited the rendered page (162KB text, ~30 `errors:` blocks across 09-09→08-25 briefs)
against live APIs at 2026-09-10 07:00Z (image `ai-team-fixes-20260909-r3`).

## Live-verified (already fixed — page showed pre-deploy briefs)

| Page error | Live evidence |
|---|---|
| `precheck-*-quality/actions/health unreachable` | 200 with `X-API-Key: $INGEST_API_KEY`; failures were the 09-09 pod rollout (precheck files on host at 05:00/10:15 ET are 24-byte `{"error":"unreachable"}`) |
| `health compute deadline (4000ms) exceeded` | health ok; the 8:00/9:00/14:15Z `precheck-*-health.json` snapshots captured the synthetic down |
| `FM exposure openCount 0 vs Mongo 9` | `/api/exposure` Fund Manager `openCount:9`, `grossQty:588.18` |
| `SPY/QQQ quotes unavailable (no sqlite)` | `/api/market` SPY 762.40 priced (marketQuotes backfill) |
| `quality overall down with all checks pass:true, no named check` | `/api/quality` overall trusted, 5/5 named levels |
| `real MT4 tick feed absent since 08-21 / synth-filled bars` | `signal-api /healthz` `all_symbols_fresh:true`, 5/5 ages ~41s, `stale_symbols:[]` |
| `consumers no ADMIN key` / `SignalExecutor logs returns 0` | host precheck now `X-API-Key`; EA renamed SignalTrader at v3.04, EA v3.14 live |
| `Mongo unreachable (DNS)` | transient 09-04; risk_snapshots fresh |

Next scheduled runs refresh the page (HSI 09:00Z, MT4 14:15Z, FM ~17:20Z).

## Live defect fixed — `/api/health` false-down cascade

- Symptom: pod events showed recurring readiness/liveness `context deadline exceeded`
  on `/api/health` (2m and 28m before audit); route cold time 3–4.3s, and past the
  4s deadline it returned a synthetic `overall:"down"`. That down propagated to
  `/api/quality` (health verdict inheritance) → every AI precheck reported quality
  down / deadline exceeded.
- Root cause: `lib/health.ts` recomputed the full 5-upstream model every
  `HEALTH_TTL_MS` (8s) and made every caller during a slow recompute await the
  deadline race instead of using the previous report.
- Fix: stale-while-revalidate. After the fresh-cache check, if `_healthCache`
  exists, return it immediately with `cached:true, stale:true`; the in-flight
  refresh still lands in cache. The deadline fallback now only covers the first
  call after a cold start (no report to serve).
- Deploy `health-swr-20260910-r1` (digest
  `sha256:fc9f5a98354c831ca8372a28aae7a98eed7113ae3e1bc9a68665987e2c5e9179`),
  tests 106 vitest + typecheck + lint + build green.
- Live evidence: 20 polls over 40s — all ≤1.3s, `overall:ok`, `stale:true`
  appears exactly when the report crosses 8s; no probe failures after the
  first ~15s of cold start.

## Still open — not dashboard-side

- **WTI bleed** (`mt4-wti-bleed`): 20% WR / 20 trades (net +$52.41) — strategy
  review with backtest evidence per repo rules.
- **Signal starvation**: XAUUSD 21d / USDINDEX 20d / SPX500 12d silent plus
  BTCUSD/USDINDEX H1 gaps — engine-side.
- **Alpaca SIP 403** on bars — account entitlement (user action); yfinance fallback works.
- **FRED DGS10 502** → regime on 7/8 series.
- Host: SPY MagicMock junk-order cleanup (`fm.spy-junk-orders-cleanup-2026-09-09`)
  and `signals.jsonl` compaction (`mt4.appr-store-compact-2026-09-08`) both
  approved, agent-pending; sleeve engine EOD exit 124 (non-fatal); HSI
  journal-vs-pnl-cron realized skew (+$12 vs $0, watch).
- `exposure-concentration` HSI 100% with one explore position is expected noise;
  consider exempting single small books.
- ~~HSI market precheck expects an HSI quote in `/api/market` (indices group has
  none) — either add HSI or drop the expectation (host-side).~~ **Fixed host-side
  2026-09-10**: `hsi-decision.sh` DATA_CTX now reads the HSI quote from
  `hsi/data/processed/hsif_snapshots.jsonl` (last row: last/bid/ask/cash_last)
  and documents that `/api/market` carries no HSI. `/api/market` unchanged.

## Gotchas

- `/api/health` always returns HTTP 200 — kubelet probes only see status, so the
  synthetic deadline-down never fails readiness by itself; route **latency** is
  what trips probe timeouts.
- Cold start still can fail one readiness probe (`connection refused` at 5s,
  `deadline exceeded` while Mongo warms up ~11s). Self-resolves in ~15s; liveness
  `initialDelaySeconds:15` avoids restarts.
- AI precheck curls (`~/financial-assistance/scripts/ai-team/ai-team-common.sh:67-85`)
  write bare `{"error":"unreachable"}` on failure — no HTTP code/timeout reason.
  Deploys during precheck windows are therefore invisible; **hardening applied
  2026-09-10**: `-m 45 --retry 2 --retry-delay 2` (was `-m 20`). Status capture
  still not applied.
- `/api/quality` was the last heavy route with no cache (full validators + health
  + Mongo fan-out, 6–13s cold). Follow-up deploy `quality-cache-20260910-r1` gives
  it the same 30s TTL + single-flight pattern as `/api/actions` (env
  `QUALITY_CACHE_TTL_MS`). Live: quality 6.5s → 0.46s, actions 5.3s → 0.39s.
  Host precheck then captured all 7 HSI JSONs in 3.9s.
