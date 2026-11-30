# MiroFish pilot — shared paper decision research sidecar

Installed 2026-08-18. The upstream AGPL-3.0 project runs unmodified as a
standalone HTTP sidecar; trading systems talk to it via REST only. No MiroFish
source is copied into the dashboard or trading engines.

## Decision roles (paper / mirror only)

| System | Producer | Consumer | Bounded effect |
|---|---|---|---|
| Fund Manager | After-close SPY snapshot + forecast (`fm_mirofish_forecast.py`) | `signals/mirofish_tilt.py`, `execution/orders.py` | Native BUY may move toward HOLD by ≤0.02; surviving new BUY size may shrink ≤10% |
| HSI Options | HK news/IV/state rehearsal (`scripts/mirofish-rehearsal.py`) | `hsi.mirofish_gate` | Risk-off/high-vol shrinks larger sleeves; quantity-one entries block |
| Polymarket | 4-hour BTC+ETH paper-engine seed + one-round simulation (`scripts/mirofish_polymarket.py`) | `engine.advisor` | Directional micro-bet P(Up) adjusts ≤3¢; maker/arb/risk/live paths untouched |
| MT4 Signals | Event hooks only | None | Context-only; no per-signal simulation |

Every consumer requires a versioned, fresh, provenance-complete artifact and
fails neutral on missing/stale/malformed/undelivered output. Dashboard
`/mirofish` hooks remain advisory review requests; decision influence lives in
the individual paper engines.

## Start

1. Fill `.env` with an OpenAI-compatible LLM endpoint and either Zep Cloud or
   local memory (`ZEP_API_URL=http://172.17.0.1:8490/api/v2`,
   `ZEP_API_KEY=local-memory`; see `ZEP-LOCAL.md`).
2. `./run-sidecar.sh start`.
3. UI: http://127.0.0.1:3900 · API: http://127.0.0.1:5001
4. Smoke: `curl -s http://127.0.0.1:5001/api/simulation/list`

## Cadence and state

- FM: weekdays 16:45 ET, NYSE calendar aware; canonical state in
  `~/.mirofish/fm/forecasts.jsonl`.
- HSI: weekdays 06:00 ET, HKEX calendar aware; canonical state in
  `~/.mirofish/runs.jsonl`.
- Polymarket: every 4 hours, 24/7; artifacts in
  `upstream/prediction-market/.mirofish-polymarket/{pending,posted}`.
- `scripts/mirofish-slot-watchdog.py` checks expected slots every 15 minutes,
  retries one missed start per session, and pushes status to `/mirofish`.

## Kill switches

- FM: `FM_MIROFISH_ENABLED=0`, `FM_MIROFISH_TILT_ENABLED=0`,
  `FM_MIROFISH_SIZING_ENABLED=0`.
- HSI: `MIROFISH_ENABLED=0` (producer), `mirofish_gate.enabled: false`
  (consumer).
- Polymarket: `PM_MIROFISH_ENABLED=0` (producer),
  `ENGINE_MIROFISH_MODE=off` (consumer). The advisor forces itself off if
  either live-trading flag is enabled.
- Shared sidecar: stop the container; all consumers expire to neutral.

Token budget is shared. The gateway default is 600 requests / 1M input / 1M
output tokens per day so FM, HSI, and six Polymarket runs fit; keep HSI rounds
≤12 and Polymarket to one round / three agents. Watch gateway usage and
hard-stop status before increasing cadence.
