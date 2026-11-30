---
title: EA v3.12 bar-upload deadlock fix (iBars ceiling & synth-fill decoupling)
date_modified: 2026-09-02
tags: [ea, mt4, signaltrader, v312, bar-upload, deadlock, ibars, synth-fill, live-verify]
status: active
related: [INDEX, ea-v311-staleness-clock-fix-2026-08-26, live-verify-round3-2026-08-25]
---

# SignalTrader.mq4 v3.12 — bar-upload deadlock fix

Feature `ea-bar-upload-deadlock-fix`, 2026-09-02.

## The bug (field-proven)

In `SignalTrader.mq4` v3.04–v3.11, `UploadLatestClosedBar()` checked `if (barCount > g_lastBarCount[idx])` to detect new closed bars:

```mql4
if(barCount > g_lastBarCount[idx])
{
   // Normal bar upload path...
   return;
}

datetime brokerNow = TimeCurrent();
datetime synthAnchor = g_lastSynthPosted[idx];
if(synthAnchor == 0) synthAnchor = g_lastUploaded[idx];
if(synthAnchor > 0 && latestClosed == g_lastUploaded[idx] && brokerNow >= synthAnchor + 90)
{
   // Synth fill path...
}
```

In MT4, once the chart buffer fills up to the terminal's *"Max bars in chart"* limit (typically 5,000 bars), `iBars()` stops increasing when new bars form—the history window simply shifts. As a consequence:
1. `barCount > g_lastBarCount[idx]` evaluates to **false**, silently dropping real bar uploads.
2. The fallback synthesiser required `latestClosed == g_lastUploaded[idx]`, which also failed because `latestClosed` had moved ahead in MT4 (`latestClosed > g_lastUploaded[idx]`).
3. Every live symbol permanently froze as soon as its chart reached max bars (XAUUSD, BTCUSD, USDINDEX, WTI, SPX500 all froze at different times on Sep 1–2).
4. Meanwhile, symbols without real ticks (EURUSD, USDJPY, GBPUSD) kept uploading because `latestClosed == g_lastUploaded[idx]` remained true.

## The fix

In [`SignalTrader.mq4`](file:///home/herbert/signal-algo-trade/releases/mt4/unified-ea/v3.0-merged/SignalTrader.mq4):
1. Detect new real bars via buffer-invariant open-time advancement:
   `if (latestClosed > g_lastUploaded[idx])`
2. Decouple the synthesiser fallback so flat fills fire whenever `brokerNow >= synthAnchor + 90` without requiring strict `latestClosed == g_lastUploaded[idx]` equality.
3. Bump `#property version "3.12"` and `string EA_VERSION = "3.12";`.

## Deploy (user action required)

1. Copy [`SignalTrader.mq4`](file:///home/herbert/signal-algo-trade/releases/mt4/unified-ea/v3.0-merged/SignalTrader.mq4) to MT4 terminal `MQL4/Experts/`.
2. Compile in MetaEditor (F7).
3. Re-attach on the chart (or restart MT4 terminal).
4. Verify `/healthz` reports `ea_version: "3.12"` and `all_symbols_fresh: true`.
