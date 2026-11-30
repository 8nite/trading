# Daily Monitor — 2026-05-26 (Tuesday)

## Actions Performed

### Strategy Files Fixed
| Instrument | Change | Reason |
|---|---|---|
| XAUUSD | Reverted MinBreak 0.30%→0.12%, MinTP 0.50%→0.20% | May 22 recalibration killed signal generation — zero signals for 4 days |
| BTCUSD | Enabled Trade Shorts (false→true) | BTC dropped from $95k→$75k in 2026; longs-only in bear market = 0 signals |
| SPX500 | Enabled Trade Longs (false→true) | S&P at $5,900+; shorts-only in bull market = 0 signals ever |
| USDINDEX | Enabled Trade Longs (false→true) | DX ranging near $98-99; shorts-only = 0 signals ever |

### PVC Store Compacted
- Before: 51MB / 134,561 lines
- After: 19MB / 50,062 lines (62% reduction)
- Method: `filter-cap.py` (keeps all bars/signals/acks/positions + 40K most recent logs)
- Procedure: scale-down → run filter → swap files → scale-up

### Optimization Pipeline Reset
- `loop_iteration`: 4 → 0 (allows next loop to run)
- `expansion5` window: 2026-01-01 to 2026-04-17 → 2026-01-01 to 2026-05-26
- Cron will restart pipeline at 2AM ET tomorrow (May 27)

### K8s ConfigMap Updated
- All 5 strategy `.pine` files synced to `signal-api-strategy` ConfigMap
- Deployment restarted, pod healthy

## Current State (post-fix)

### Signal Generation (api-strategy-engine logs ~12:00 UTC)
| Symbol | Signals Generated | Status |
|---|---|---|
| WTI | 3 per bar | Working — all duplicates (same zone patterns) |
| XAUUSD | 0 | No breakouts found even with MinBreak=0.12% |
| BTCUSD | 0 | No breakouts (shorts now enabled) |
| USDINDEX | 0 | No breakouts (longs now enabled) |
| SPX500 | 0 | Out of session (0935-1600 ET; it's 8AM ET) |

### Root Cause Analysis
**SPX500**: Session filter blocks — correct behavior until 9:35 AM ET.  
**XAUUSD/BTCUSD/USDINDEX**: Engine runs 1000 bars per symbol per ingest. `signals_generated=0` means the `detectBreakout` function finds no bars meeting all criteria (zone strength + consolidation + min break distance + confirmation). Parameters may still be too restrictive for current 2026 market regimes, or price is not forming consolidation zones at current levels.

### Pipeline: Why It's Silent
The engine IS processing bars (1000 bars processed per symbol per ingest). It's just not finding any breakout conditions that pass all filters. This is not a bug — it means the S&R breakout edge is genuinely absent or the parameters are too restrictive for May 2026 conditions. The loop 5 regime test already found structural losses across all instruments in 2026 (even before these fixes).

### Post-Market Check (17:01 UTC / 1:01 PM ET)
- SPX500 still showing `signals_generated=0` even during session hours (1PM ET)
- All non-WTI symbols confirmed 0 signals generated throughout day
- Store size: 57K lines / 21.0 MB — grew 2MB since AM compaction
- Next optimization pipeline: May 27 2AM ET

### Next Steps
1. Optimization pipeline runs at 2AM ET May 27 — will re-test all instruments with 2026 data through May
2. Consider further parameter loosening (MinBreak→0.05%, MinTP→0.10%) if still no signals after 24h post-fix
3. Consider that S&R breakout strategy may be regime-dependent and correctly silent in non-shock 2026
4. Store size growing fast — schedule re-compaction if >30MB
5. SPX500 confirmed not generating even in session — parameter mismatch confirmed (not session filter)
