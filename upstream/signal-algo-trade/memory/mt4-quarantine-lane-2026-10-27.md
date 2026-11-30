---
title: MT4 quarantine lane 2026-10-27 — losing-pattern flow tagged, not blocked
date_modified: 2026-10-27
tags: [mt4, quarantine-lane, magic-number, deployment, profitability]
status: deployed-validating
related: [[wti-flip-long-2026-10-14]], [[LATEST-SUMMARY]], [[dynamic-lot-sizing-2026-06-02]]
---

# MT4 quarantine lane — 2026-10-27 (live)

## Directive

User 2026-10-27, after the profitability review (XAU 17% WR / PF 0.64,
BTC LONGs 0/3 −$153): keep taking losing-pattern trades (learning data)
but tag them with a **different EA magic number** so analysis can split
live edge vs quarantine flow. No blocking, no closing.

## Design (server tags, lanes independent, half lots)

- **Live magic** `26032601` (unchanged, `EA_MAGIC_NUMBER`).
- **Quarantine magic** `26032602` (`EA_QUARANTINE_MAGIC_NUMBER`, served as
  `quarantine_magic_number` in `/api/v1/config`, EA v3.16).
- **Lane rule** `QUARANTINE_LANES="XAUUSD:LONG,BTCUSD:LONG"` — pure
  function of symbol+direction, single source of truth in server config.
  Empty = zero behavior change. CLOSE never quarantined.
- **Size** `QUARANTINE_LOT_MULT=0.5` — suggested lots halved, renormalized
  down to broker lot_step with min_lot floor.
- **Independence**: risk-engine `MaxPositionsPerSymbol` counts same-lane
  only (max 1 live + 1 quarantine per symbol); EA one-trade-at-a-time is
  per-lane; CLOSE signals close **both** lanes (strategy exits flatten all
  managed flow).
- **Ground truth**: EA sends `magic` per position in sync; server derives
  `Position.quarantine` from executing magic (immune to later rule edits).
  Signals carry `quarantine` top-level (EA parses pre-metadata, same D8
  rationale as suggested_lots). MT4 comment gets `Q` suffix
  (`sig:<id>Q`) for terminal-side filtering.
- **Back-compat**: pre-v3.16 EAs send no magic → live lane; stored
  positions without the fields read as live. Old server builds ignore the
  EA's `magic` key (strict decoder check: verify before deploy).

## Changes

- `signal-api/internal/model/types.go`: `Quarantine` on
  PublishSignalRequest/Signal/Position; `Magic` on Position.
- `signal-api/internal/config/config.go`: `EAQuarantineMagicNumber`,
  `QuarantineLanes` (+ `parseQuarantineLanes`, fail-open on typos),
  `QuarantineLotMult`, `IsQuarantineLane`.
- `signal-api/internal/api/server.go`: `tagQuarantineLane` (before
  gate/risk) + `scaleQuarantineLots` (after lots computed) on both ingest
  and publish paths; `quarantine_magic_number` in `/api/v1/config`;
  sync-time lane derivation from magic.
- `signal-api/internal/risk/engine.go`: per-lane position cap.
- `signal-api/internal/store/file_store.go`: persist `Quarantine` on
  signals; `Magic`+`Quarantine` in `positionsEqual`.
- `ea/SignalTrader.mq4` v3.15→v3.16 (dashboard repo, canonical EA source):
  lane helpers, per-lane blocking, dual-lane CLOSE/sweep/sync, `Q`
  comment, exec-queue pinned to live lane (MQL4 structs not zero-init —
  garbage-bool hazard).
- Dashboard: `ReconRow.lane` + lane column on `/mt4-signals`,
  `SystemPnl.quarantine` subtotals in `lib/pnl.ts`.
- k8s: image `mt4-quarantine-lane-20261027`, `QUARANTINE_LANES` env.

## Verification

- `go build ./...`, `go vet`, `go test ./...` green (incl. new
  `TestParseQuarantineLanes`, per-lane risk test).
- Dashboard: `tsc` clean, vitest 200 pass (incl. new lane test).
- Post-deploy: `/api/v1/config` shows `quarantine_magic_number: 26032602`;
  next XAU LONG / BTC LONG signal carries `"quarantine":true` with ~half
  lots; EA v3.16 syncs it under magic 26032602.

## Review

After 20 quarantine closes: if quarantine WR/PF corroborate the live
verdicts (XAU long-only unprofitable, BTC longs toxic), promote to
direction kill (like the WTI flip precedent) or keep as reduced-size
learning flow. Rollback: clear `QUARANTINE_LANES` + rollout restart
(EA keeps working — all signals serve live lane).
