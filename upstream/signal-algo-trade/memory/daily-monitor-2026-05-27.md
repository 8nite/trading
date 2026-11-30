# Daily Monitor — 2026-05-27 (Wednesday)

## Key Improvements vs Yesterday

| Metric | May 26 | May 27 | Delta |
|--------|--------|--------|-------|
| XAUUSD last signal | May 22 (4 days stale) | TODAY 12:25Z | ✅ Signal generation restored |
| WTI signals | Steady (49) | Steady (48) | ✅ Consistent |
| BTCUSD signals | 0 ever | 0 ever | ❌ No change |
| SPX500 signals | 0 ever | 0 ever | ❌ No change (in-session at 1PM ET) |
| USDINDEX signals | 0 ever | 0 ever | ❌ No change |
| Store size | 21 MB / 57K lines | 30 MB / 82K lines | ⚠️ Grew 9MB in 24h |
| Pod restarts | 0 | 0 | ✅ Stable |
| EA polling | Healthy | Healthy | ✅ Stable |

## Critical Findings

### 1. XAUUID Signal Back — But NOT ACKed
XAUUSD generated its first signal in 5 days (LONG @ 4455.02, 2026-05-27T12:25Z). However, the executor did NOT acknowledge it — no ACK entry in the signal record. The signal expired at 12:30Z without being picked up.

**Investigation needed:** The executor was online and polling every ~5s during that time. Possible causes:
- Timing race: signal published between poll cycles, expired before next match
- Symbol-specific filter in EA (maybe XAUUSD excluded from auto-trading on MT4 side?)
- EA internal error that didn't bubble up to API logs

### 2. Non-WTI Signal Starvation Continues
BTCUSD, SPX500, USDINDEX: zero signals ever. The engine processes 1000 bars per cycle for each. No zone breakouts found. The May 26 config changes (shorts for BTCUSD, longs for SPX500/USDINDEX, MinBreak reduction for XAUUSD) only helped XAUUSD.

### 3. Duplicate Signal Issue for XAUUSD
Each engine cycle generates 1 signal for XAUUSD but signals_published=0 (duplicate dedup). The same zone/breakout is being detected repeatedly without price moving enough to invalidate it.

### 4. Store Growth Accelerating
30MB / 82K lines. Grew from 21MB (May 26 compaction) to 30MB in ~24h — 43% daily growth. Compaction needed.

## Action Items

1. **[HIGH] XAUUSD not ACKed** — Requires MT4 terminal access to investigate EA side. Check if EA trades XAUUSD, if symbol is enabled in terminal, or if there was a timing race.
2. **[HIGH] Store compaction** — 30MB / 82K lines exceeds threshold. Schedule structured compaction before next daily monitor. Do NOT use raw tail.
3. **[MED] Non-WTI signal starvation** — Params still too tight for BTCUSD/SPX500/USDINDEX. Optimization pipeline at 2AM ET should address. If no improvement by May 29, consider further loosening.
4. **[LOW] XAUUSD duplicate signals** — Not a bug per se (dedup works) but suggests the strategy may republish the same zone many times. Monitor for price movement.

## Engine Processing Status
- All 5 symbols: 1000 bars processed per cycle ✓
- Signal gen: only XAUUSD (1/cycle, duplicate)
- Timing: API responding normally, no latency issues
- All pods healthy (0 restarts)
- Bar freshness: all symbols < 3 min latency

## Per-Symbol Signal Record

| Symbol | Signals (last 50) | Last Signal | ACK Rate | Est. Daily Rate |
|--------|-------------------|-------------|----------|-----------------|
| WTI | 48 | Today 04:25Z | 46/48 (96%) | ~6-8 signals/day |
| XAUUSD | 2 | Today 12:25Z | 1/2 (50%) | ~0.5 signals/day |
| BTCUSD | 0 | never | N/A | 0 |
| SPX500 | 0 | never | N/A | 0 |
| USDINDEX | 0 | never | N/A | 0 |
