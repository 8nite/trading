# BTCUSD Pine Releases

## LIVE
- `v2026-08-02-strong-zones/` — **LIVE since 2026-08-02**. `i_min_signal` 15→80 (formation-property
  win; PF 1.13→1.23+, validated across 4 windows). Archive == `signal-api/strategy/BTCUSD_v2026-08-02-strong-zones.pine`.

## Rollback target
- `v2026-05-28-h1/` — prior live (i_min_signal=15, PF 1.13). Retained for rollback.

## Research (rejected — see memory/vol-target-and-regime-filter-2026-08-02.md)
atr-trail, voltarget-regime, funding, velocity-size, time-exit, high-proximity, zone-tightness (width variant).
All rejected with documented structural reasons; the i_min_signal change is the only promotion from the session.

## Rule
When Pine logic changes for BTCUSD, add a new version folder here instead of overwriting an older one.
