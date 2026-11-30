---
title: EA v3.14 remote execution queue (API→terminal market orders + info queries)
date_modified: 2026-09-05
tags: [mt4, ea, exec-queue, market-orders, deploy]
status: active
related: [ea-v313-lot-spec-extension-2026-09-05.md]
---

# EA v3.14 — remote execution queue

The API can now request anything from the terminal at any time: the EA polls
a command queue on its 1s timer tick and posts back a result per command.

## Protocol

- `POST /api/v1/exec/commands` (admin key only) — enqueue one command:
  `MARKET_BUY | MARKET_SELL | GET_SPEC | GET_ACCOUNT`.
  Market orders REQUIRE `symbol` + `stop_loss` (refused 400 without SL);
  optional `lots`, `take_profit`, `note`, `ttl_seconds` (default 300, clamp 5–3600).
- `GET /api/v1/exec/commands/poll?consumer_id=` (consumer key) — returns pending
  commands with `age_seconds`; marks them delivered. Entry commands are
  WITHHELD while the risk kill-switch denies new entries (stay PENDING to TTL).
- `POST /api/v1/exec/results` (consumer key) — `{command_id, ok, ticket?,
  price?, lots?, message, data?}`. Repeats are idempotent (`duplicate:true`).
  Failure requires `message`. Unknown id → 404 (terminal, no retry).
- `GET /api/v1/exec/commands?status=&limit=` (admin + publisher) — newest-first
  history with results; pending-past-TTL shows as `EXPIRED`.

## Server implementation

- `internal/model/types.go`: `ExecCommand{ID,Type,Symbol,Direction,Lots,StopLoss,
  TakeProfit,Note,Status,CreatedAt,ExpiresAt,DeliveredAt,Result}` + statuses
  `PENDING/DONE/FAILED` (+ display-only `EXPIRED`) + request types.
- `internal/store/file_store.go`: `execCommands` map + `orderedExecIDs` (cap
  1000), enqueue/pending/delivered/result/list/get, 24h retention prune for
  finalized commands, persisted in snapshot + compact replay.
- `internal/api/server.go`: 4 handlers + routes, `exec_poll_seconds` in
  `/api/v1/config` (from `EA_EXEC_POLL_SECONDS`, default 1).
- Kill-switch: enqueue of MARKET_* returns 409 while halted; poll withholds.
- Tests: `TestExecQueueLifecycle` (roles, validation, poll→result→idempotent
  repeat→list/filter) + `TestExecQueueStoreExpiry` (TTL + retention prune).

## EA implementation (v3.14)

- Polls every `g_cfgExecPollSeconds` (default 1, server-configurable) inside
  `OnTimer`; transport failures warn at most once/minute (no log flood).
- `MARKET_BUY/SELL` → builds a `SignalPayload` (entry 0 = market, UTC
  `signalTime`) and calls `ExecuteSignal(signal, true)` — same SL/staleness/
  one-trade/managed-trade guards, same magic number. Every terminal path posts
  a result via `MaybePostExecResult`; signal ack is skipped for exec path.
- EA-side freshness: drops commands older than `g_stalenessMaxAgeSeconds`.
- `GET_SPEC` → live `MarketInfo` spec JSON (same fields as lot-spec posts);
  `GET_ACCOUNT` → balance/equity/margin/free-margin/currency JSON.
- Dedup: command ids flow through the existing `g_processedSignals` ring, so
  redelivery after a result post is a no-op (server results idempotent too).

## Releases / deploy

- EA source: `releases/mt4/unified-ea/v3.14-exec-queue/SignalTrader.mq4`
  (md5 `d4a9ccae9310bb474b2a66b02f07701d` at packaging).
- Server image tag: `mt4-execqueue-20260905` (see `memory/k8s-deploy-*.md`).
- STRICT ORDER: deploy server first (old EA ignores unknown `/config` field),
  then compile v3.14 in MetaEditor + attach in MT4 terminal.
- Rollback server: re-apply previous image tag from deploy history.

## Usage

```bash
# market buy 0.07 WTI with stop (admin key)
curl -X POST $API/api/v1/exec/commands -H "X-API-Key: $ADMIN" \
  -d '{"type":"MARKET_BUY","symbol":"WTI","lots":0.07,"stop_loss":90.5,"take_profit":92.0}'
# broker max-lot query (answer lands in results within ~2s)
curl -X POST $API/api/v1/exec/commands -H "X-API-Key: $ADMIN" \
  -d '{"type":"GET_SPEC","symbol":"WTI"}'
# watch outcomes
curl "$API/api/v1/exec/commands?limit=5" -H "X-API-Key: $ADMIN"
```

## Gotchas

- EA compiles ONLY in MetaEditor/MT4 terminal — no Linux compile check;
  new-section brace/paren balance verified by script (26/26, 173/173).
- Avoid double quotes inside `note` (EA-side flat JSON parse truncates them).
- `GET_SPEC` needs the symbol in Market Watch (`SymbolSelect`); symbolless or
  unknown-id results are terminal failures, not retries.
