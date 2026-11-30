# Unified EA

The merged collector + executor EA. Replaces the separate `publisher-ea/` (SignalBarCollector) and `executor-ea/` (SignalExecutor) tracks.

## Why unified

The server's `POST /api/v1/bars/ingest` response includes `signals.items` — any newly generated signal is returned to whoever posted the bar. The prior architecture split collection (collector EA) from execution (executor EA), so neither side read this field. Merging into one EA gives it direct access: it posts a bar, parses the signals in the response, and executes immediately. Zero-latency signal delivery without polling, WebSocket, or bridge.

See `v3.0-merged/RELEASE.md` for the full architecture + deploy guide.

## Active release

- `v3.0-merged/` — current. Source complete, awaiting broker push.

## Retired tracks (kept for history/rollback)

- `../publisher-ea/releases/SignalBarCollector.mq4` v2.03 — last separate collector
- `../executor-ea/releases/SignalExecutor.mq4` v2.10 — last separate executor (stable)
- `../executor-ea/v2.11-bar-event-bridge/SignalExecutor.mq4` v2.11 — intermediate, superseded by v3.0 before live deploy

## Deploy boundary

This EA runs on the **MT4 broker terminal** (Windows host). It is NOT deployed to k8s.
The user compiles the `.mq4` in MetaEditor and attaches it to a chart. No server-side
changes are required — the merged EA uses only existing signal-api endpoints.
