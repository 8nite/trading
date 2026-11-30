# Pine Releases

Pine releases are grouped by instrument first, then by version.

## Instrument Tracks

| Instrument | Path | Notes |
|---|---|---|
| `XAUUSD` | `releases/pine/XAUUSD/` | Gold. **LIVE snapshot = `v2026-06-19-zone-fix`** (matches `signal-api/strategy/XAUUSD_v2026-05-22-recalibrated.pine`; archived 2026-08-02 to restore rollback parity). Config: `i_merge=2`, `i_max_zone_w=15`, `i_min_break=0.12`, `i_min_tp=0.20`, FB exit on, `i_min_sl=2000`. Full-year PF 0.65 (no shorts), no regression on 2025 shock regime (PF 3.90). Prior `v2026-05-22-recalibrated` archive holds the pre-rollback 0.30/0.50 config (zero-signal state, superseded deliberately). |
| `DXUSD`  | `releases/pine/DXUSD/`  | USD Index. **LIVE = `v2026-06-27-h1`** — SHORT-only H1, full year PF=1.20 N=60. Research: `v2026-08-02-voltarget-regime` — **Module B (vol-regime filter) = PROMOTION CANDIDATE**, PF 1.20→1.27 (filtered 6 false breakouts, default z=2.0 not swept). Module A PF-neutral. Awaiting ~1mo fresh data to confirm before promoting. See `memory/vol-target-and-regime-filter-2026-08-02.md`. Earlier M1-only configs superseded. |
| `USA500` | `releases/pine/USA500/` | S&P 500. `v2026-03-26-initial` remains the high-PF shock profile (2wk PF=3.41 N=15) but is start-date anchored (1yr collapses to N=2 when March context is included). New repair candidate `v2026-04-16-context-stable` sets LB=200 and removes that collapse (1yr N=13 PF=1.05) but is not promoted due weak edge. |
| `WTI`    | `releases/pine/WTI/`    | Crude oil. **LIVE = `v2026-08-14-overlap-session`** (M1 shorts, `i_min_sl=600`, **`i_session='0300-1100'` ET** — London/NY overlap only; pre-registered from cost research, both regimes improve: 2026 PF 1.94→3.68, 2025-04 OOS isolation PF 0.78→1.24; NY-only 0900-1600 failed OOS PF 0.52 and was rejected). Prior LIVE `v2026-07-04-stops-fix` (24h) archived. Research: `v2026-08-02-voltarget-regime` — INCONCLUSIVE. `min_break=0.15` tested rejected (regime-locked OOS PF 0.83). Earlier `v2026-04-16-*` superseded. |
| `BTCUSD` | `releases/pine/BTCUSD/` | Bitcoin. 24/7. **LIVE = `v2026-05-28-h1`** (H1 both-dir, i_min_signal=15, PF1.13). **★ PROMOTION CANDIDATE: `v2026-08-02-zone-tightness`** — `i_min_signal` 15→80 lifts PF +0.10→+0.27 across 4 windows (passes shifted-window doctrine check); deploy = one-line default change. Research candidates (all REJECTED, see structural theorem in `memory/vol-target-and-regime-filter-2026-08-02.md`): `v2026-08-02-atr-trail`, `voltarget-regime`, `funding` (pipeline reusable), `velocity-size` (scale-invariance theorem), `time-exit` (cold-start artifact; produced shifted-window check §4), `high-proximity` (zero-variance). Seasonality dirs (8/1) in flight. |

## Rule

New Pine releases should be stored like this:

`releases/pine/<INSTRUMENT>/vYYYY-MM-DD-short-label/`

Example:

`releases/pine/XAUUSD/v2026-03-26-breakout-confirmation-fix/`
