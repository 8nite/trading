---
title: EA v3.13 lot-spec extension
date_modified: 2026-09-05
tags: [mt4, ea, symbol-spec, lot-sizing, signal-api]
status: active
related: [dynamic-lot-sizing-2026-06-02, suggested-lots-publisher-default-bug-2026-07-20]
---

# EA v3.13 — full lot spec in symbol-spec payload

## Why
Live specs disagreed with realized fills by ~10x (WTI spec implied 1000/unit vs
~100 observed; SPX spec implied 1.0 vs ~10 observed). The old payload carried
only tick_size, tick_value, min/max/step, so the server could not cross-check
tick math against broker contract size. See dashboard
`memory/mt4-profitability-fix-plan-2026-09-05.md` §1c.

## What changed
- `releases/mt4/unified-ea/v3.0-merged/SignalTrader.mq4` 3.12 → 3.13.
- `PostSymbolSpec` now also sends `point` (MODE_POINT), `digits`
  (MODE_DIGITS), `contract_size` (MODE_LOTSIZE).
- Server (`signal-api/internal/model`, `internal/store`, `internal/api`)
  accepts and stores the three optional fields; legacy payloads without them
  still work. `GET /api/v1/symbol-spec` returns them; upsert logs them.
- Test: `TestSymbolSpecExtendedLotFields` (extended stored, legacy accepted,
  negative rejected). Full `go test` on touched packages PASS.

## Deploy order (strict)
1. Deploy the server build containing point/digits/contract_size FIRST. DONE
   2026-09-05: image `signal-api:mt4-lotspec-20260905` live, health ok, 5
   specs replayed intact. The server uses `DisallowUnknownFields`, so EA v3.13
   attached to an old server gets HTTP 400 on every spec post.
2. Then compile + attach EA v3.13 in the MT4 terminal (user step, cannot be
   done from here). Drop-in file:
   `releases/mt4/unified-ea/v3.13-lot-spec/SignalTrader.mq4`
   (md5 8be44227c28801dc030f7c082b0b7c4d, identical to the working-tree file).
   Verify `Starting v3.13` in the log and
   `/healthz` + `/api/v1/consumers` report ea_version 3.13.
3. Then `GET /api/v1/symbol-spec` should show point/digits/contract_size per
   symbol. Compare `tick_value/tick_size` against realized
   `profit/(price_move*lots)` per symbol before trusting calculated sizing.

## Deviation
No `.bak-v312` snapshot was taken before editing (prior upgrades kept
`.bak-vNNN` copies). Exact v3.13 hunks: `#property version`, `EA_VERSION`,
v3.13 history comment, `pointSize`/`contractSize` locals, extended payload
lines in `PostSymbolSpec`. Nothing else in the EA was touched.
