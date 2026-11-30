# v2026-06-19-zone-fix — XAUUSD PROD snapshot

**This is the LIVE runtime snapshot.** `signal-api/strategy/XAUUSD_v2026-05-22-recalibrated.pine`
matches this byte-for-byte (sha256 `db03f21ee399ec447e90134aa794febe49f99c7e8f5c2652cef4adad602cc23c`).
Archived 2026-08-02 to close the version-drift gap (prior `v2026-05-22-recalibrated` archive
held a stale pre-rollback config).

## Config as-shipped (diff vs `v2026-05-22-recalibrated` archive)

| Param | v2026-05-22 archive | This release (live) |
|---|---|---|
| `i_merge` | 0 | **2** (2026-06-19 zone-geometry fix) |
| `i_max_zone_w` | 7 | **15** (2026-06-19, SL/zoneW 4-8x → normal) |
| `i_min_break_pct` | 0.30 | **0.12** (2026-05-26 rollback — 0.30 killed signals) |
| `i_min_tp_pct` | 0.50 | **0.20** (2026-05-26 rollback) |
| `i_use_fb` | false | **true** |
| `i_min_sl` | 12 | **2000** ($20 @ mintick 0.01, 2026-06-19 inverted-U sweet spot) |

## Rollback path

To revert XAUUSD, restore `releases/pine/XAUUSD/v2026-05-22-recalibrated/tradingview-script.pine`
(or the pre-5/26 `v2026-05-22-recalibrated` archive) into the ConfigMap / `signal-api/strategy/`.
Note: reverting to `v2026-05-22-recalibrated` archive restores the ROLLED-BACK 0.30/0.50 config
that produced zero signals — that state was superseded deliberately, not accidentally.

## Validation notes

- 2026-06-19 full-year PF 0.06→0.65 (no shorts), no regression on 2025 shock regime (PF 3.90).
- Backtest runner friction: cash_per_contract $10, slippage 1 (see runtime header).