# SignalExecutor v2.11 — Bar-event polling + bridge fast-path + outage catch-up

**Date:** 2026-08-11
**Predecessor:** v2.10 (`releases/SignalExecutor.mq4`)
**Source:** `SignalExecutor.mq4` in this directory

## What changed (user-facing)

1. **Bar-arrival-triggered polling.** Instead of polling every 5s on a wall clock,
   the EA now polls immediately when a new M1 bar arrives for any symbol (the
   only moment a signal can fire). Cuts signal-to-execution latency from
   up-to-5s to ~1s (timer granularity). Wall-clock polling continues as a
   fallback for CLOSE signals and when no bars are arriving (illiquid hours).

2. **Bridge fast-path (opt-in).** New externs `BridgeFilePath` and
   `BridgeMaxAgeSeconds`. If a bridge service is running on the MT4 host and
   writing signals to `BridgeFilePath`, the EA reads them with ~0s latency and
   forces an immediate poll for the bridged symbol. If the file is missing or
   stale, the EA silently falls back to normal polling. **Default: disabled**
   (empty path). Enable only when the Python bridge (Phase 3) is deployed.

3. **Outage catch-up.** When a poll fails transiently (HTTP error / malformed
   response), the EA marks an "outage catch-up pending" flag for that symbol.
   On the next successful poll, it fires extra burst polls to catch any signal
   published during the outage window. Prevents ack-gap incidents like the
   2026-08-06 XAUUSD case where 4/4 signals expired unconsumed during an EA
   offline window.

4. **Per-symbol health tracking.** New diagnostics in heartbeat logs:
   - `last_signal=<N>s ago` on no-signal heartbeats — operator can see at a
     glance whether silence is normal cadence or a silent failure.
   - `consecutive_fails=<N>` on poll errors — surfaces extended outages.

## What did NOT change (important)

- **`timeframe=M1` in the poll URL is intentional and correct.** The server
  auto-detects H1 strategies (BTCUSD, USDINDEX) via the Pine header and
  overrides the filter in `handlePollSignal` (`server.go:700-708`). Keeping
  M1 here means the EA works unchanged regardless of which strategies are
  H1 vs M1. Do NOT "fix" this to H1 per-symbol — it will break the auto-detect
  path. See the inline comment at `PollSignal()`.

- All order-placement, risk-check, dedup, ack, sync, and non-managed-sweep
  logic is byte-identical to v2.10. The changes are purely in the **when to
  poll** decision logic, not the **what to do with a signal** logic.

## New externs

| Extern | Default | Purpose |
|---|---|---|
| `BridgeFilePath` | `""` (disabled) | Path to bridge signals file. Empty = bridge off, pure polling. |
| `BridgeMaxAgeSeconds` | `10` | Max acceptable age of bridge file entries before fallback to polling. |
| `OutageCatchupBursts` | `3` | Extra polls after a transient outage clears, to catch missed signals. |
| `BurstPollIntervalSec` | `2` | Spacing between burst polls during catch-up. |

## Deploy (user action)

1. Copy `SignalExecutor.mq4` to the MT4 terminal `MQL4/Experts/` directory.
2. Compile in MetaEditor (F7). Should compile clean with no warnings.
3. Replace the running EA on the chart (the new externs appear in the inputs
   dialog — leave `BridgeFilePath` empty until the bridge service is deployed).
4. Verify in Experts log: `Starting. Consumer=executor-...` followed by
   bar-event polls (you'll see poll activity within 1s of each M1 bar close,
   not every 5s).

## Verification checklist

- [ ] EA compiles in MetaEditor (strict mode, no warnings)
- [ ] On attach: version `2.11` reported in startup log
- [ ] Within 60s: at least one "Poll heartbeat" per active symbol
- [ ] Bar-event: polls fire within ~1s of M1 bar close (not every 5s)
- [ ] Outage simulation: stop signal-api briefly, restart → EA logs
      "Outage catch-up cleared for X" and resumes normal cadence
- [ ] Bridge off (`BridgeFilePath=""`): no errors, normal polling
- [ ] First live signal: acknowledged + order placed (same path as v2.10)

## Rollback

Replace with `releases/SignalExecutor.mq4` (v2.10) and recompile. No server-
side or config changes are required to downgrade — v2.11 is a strict superset
of v2.10 behavior when `BridgeFilePath` is empty.

## Phase 2/3 (not in this release)

- **Phase 2 (server):** new WebSocket endpoint on signal-api that pushes
  signals to connected bridge clients on publish. Separate Go change + image
  rebuild.
- **Phase 3 (bridge):** Python service running on the MT4 Windows host that
  maintains the WebSocket to signal-api and writes `BridgeFilePath`. Separate
  deliverable, installed by user.

Until Phase 2+3 are deployed, v2.11 runs in "polling-only with bar-events"
mode — which already delivers the main latency win (~5s → ~1s) without the
bridge.
